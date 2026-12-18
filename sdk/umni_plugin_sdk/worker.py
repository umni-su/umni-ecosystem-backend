import argparse
import json
import socket
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Optional

from .client import JsonRpcConnection, PluginClient
from .l10n import set_context
from .loader import load_plugin_class
from .logger import set_client as set_logger_client
from .models import SensorDTO
from .version import PLUGIN_API_VERSION, SDK_VERSION


class PluginWorker:
    def __init__(self, plugin_dir: Path, plugin_id: str, entry: str, language: str):
        self.plugin_dir = plugin_dir
        self.plugin_id = plugin_id
        self.entry = entry
        self.language = language
        self.connection: Optional[JsonRpcConnection] = None
        self.client: Optional[PluginClient] = None
        self.plugin_class = None
        self.plugin = None
        self.schema: Optional[dict] = None
        self._plugin_lock = threading.RLock()
        self._stop_event = threading.Event()

    def connect(self, port: int, token: str) -> None:
        set_context(self.plugin_dir, self.language)
        self.plugin_class = load_plugin_class(self.plugin_dir, self.plugin_id, self.entry)
        self.schema = self.plugin_class.config_class().get_ui_schema()

        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        # create_connection оставляет таймаут на сокете; для RPC нужен блокирующий режим,
        # иначе worker завершается после 10 секунд тишины.
        sock.settimeout(None)
        self.connection = JsonRpcConnection(sock, self.handle_request)
        self.client = PluginClient(self.connection, self.plugin_id)
        set_logger_client(self.client)

        self.connection.request(
            "hello",
            {
                "token": token,
                "plugin_id": self.plugin_id,
                "api_version": PLUGIN_API_VERSION,
                "sdk_version": SDK_VERSION,
                "schema": self.schema,
            },
            timeout=10,
        )

    def run(self) -> None:
        while not self._stop_event.wait(0.25):
            if self.connection is None or self.connection.is_closed:
                self._stop_event.set()
                break
        time.sleep(0.15)
        if self.connection:
            self.connection.close()

    def handle_request(self, method: str, params: dict) -> Any:
        if method == "ping":
            return True
        if method == "shutdown":
            self._stop_event.set()
            return True
        if method == "stop":
            self._stop_plugin()
            return True
        if method == "start":
            return self._start_plugin(params.get("config") or {})
        if method == "get_schema":
            return self._get_schema(params.get("config"))
        if method == "validate_config":
            return self._validate_config(params.get("config") or {})
        if method == "execute":
            self._execute(params.get("data"))
            return {"started": True}
        with self._plugin_lock:
            plugin = self.plugin
        if plugin is None:
            raise RuntimeError("Plugin is not running")
        if method == "scan_devices":
            devices = plugin.scan_devices() or []
            return [self._dump(item) for item in devices]
        if method == "set_sensor_value":
            sensor = SensorDTO.model_validate(params.get("sensor") or {})
            return bool(plugin.set_sensor_value(sensor=sensor, value=params.get("value")))
        if method == "locate":
            return bool(plugin.locate(params.get("external_id")))
        if method == "cleanup_sensors":
            fn = getattr(plugin, "cleanup_sensors", None)
            if not callable(fn):
                return {"removed": 0}
            return fn()
        raise RuntimeError(f"Unknown method: {method}")

    def _start_plugin(self, config: dict) -> bool:
        with self._plugin_lock:
            if self.plugin is not None:
                return True
            plugin = self.plugin_class(config=config, client=self.client)
            plugin.on_start()
            self.plugin = plugin
            return True

    def _stop_plugin(self) -> bool:
        with self._plugin_lock:
            plugin = self.plugin
            self.plugin = None
        if plugin is None:
            return True
        try:
            plugin.on_stop()
        except Exception:
            traceback.print_exc()
        try:
            plugin.join_worker(timeout=5.0)
        except Exception:
            traceback.print_exc()
        return True

    def _get_schema(self, config: Optional[dict]) -> dict:
        config_class = self.plugin_class.config_class
        if config:
            try:
                return config_class.model_validate(config).get_ui_schema()
            except Exception:
                pass
        return config_class().get_ui_schema()

    def _validate_config(self, config: dict) -> dict:
        try:
            self.plugin_class.config_class.model_validate(config)
            return {"ok": True, "error": None}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _execute(self, data: Any) -> None:
        with self._plugin_lock:
            plugin = self.plugin
        if plugin is None:
            raise RuntimeError("Plugin is not running")

        def run():
            try:
                plugin.execute(data)
            except Exception as e:
                if self.client:
                    self.client.log("error", f"{self.plugin_id}: execute failed: {e}")

        threading.Thread(target=run, daemon=True, name=f"{self.plugin_id}-execute-manual").start()

    @staticmethod
    def _dump(item: Any) -> dict:
        if isinstance(item, dict):
            return item
        if hasattr(item, "model_dump"):
            return item.model_dump(mode="json")
        if hasattr(item, "to_dict"):
            return item.to_dict()
        raise TypeError(f"Cannot serialize scan device: {type(item)!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--plugin-id", required=True)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--language", default="en")
    args = parser.parse_args()

    worker = PluginWorker(Path(args.plugin_dir), args.plugin_id, args.entry, args.language)
    try:
        worker.connect(args.port, args.token)
    except Exception as e:
        print(f"Plugin worker failed: {type(e).__name__}: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1
    worker.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
