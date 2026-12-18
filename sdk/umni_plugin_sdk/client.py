import json
import socket
import sys
import threading
from concurrent.futures import Future
from typing import Any, Callable, Dict, Optional

from .l10n import _
from .models import DeviceDTO


def _json_default(value: Any) -> Any:
    from datetime import date, datetime
    from enum import Enum
    from pathlib import Path

    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (set, tuple)):
        return list(value)
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


class JsonRpcConnection:
    """Двусторонний JSON-RPC по TCP на localhost."""

    def __init__(self, sock: socket.socket, request_handler: Optional[Callable[[str, dict], Any]] = None):
        sock.settimeout(None)
        self._sock = sock
        self._stream = sock.makefile("rwb")
        self._request_handler = request_handler
        self._write_lock = threading.Lock()
        self._pending: Dict[int, Future] = {}
        self._pending_lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True, name="umni-sdk-rpc")
        self._reader.start()

    @property
    def is_closed(self) -> bool:
        return self._closed

    def set_request_handler(self, handler: Callable[[str, dict], Any]) -> None:
        self._request_handler = handler

    def _send(self, message: dict) -> None:
        data = (json.dumps(message, ensure_ascii=False, default=_json_default) + "\n").encode("utf-8")
        with self._write_lock:
            self._stream.write(data)
            self._stream.flush()

    def request(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> Any:
        if self._closed:
            raise ConnectionError("RPC connection closed")
        future: Future = Future()
        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            self._pending[request_id] = future
        self._send({"type": "request", "id": request_id, "method": method, "params": params or {}})
        return future.result(timeout=timeout)

    def _read_loop(self) -> None:
        try:
            while True:
                line = self._stream.readline()
                if not line:
                    break
                try:
                    message = json.loads(line.decode("utf-8"))
                except Exception:
                    continue
                msg_type = message.get("type")
                if msg_type == "response":
                    self._resolve(message)
                elif msg_type == "request":
                    threading.Thread(
                        target=self._handle_request,
                        args=(message,),
                        daemon=True,
                    ).start()
        except Exception as exc:
            print(f"Plugin RPC read failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        finally:
            self._closed = True
            with self._pending_lock:
                for future in self._pending.values():
                    if not future.done():
                        future.set_exception(ConnectionError("RPC connection closed"))
                self._pending.clear()

    def _handle_request(self, message: dict) -> None:
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        try:
            if self._request_handler is None:
                raise RuntimeError(f"Unknown method: {method}")
            result = self._request_handler(method, params)
            self._send({"type": "response", "id": request_id, "ok": True, "result": result})
        except Exception as e:
            try:
                self._send({"type": "response", "id": request_id, "ok": False, "error": str(e)})
            except Exception:
                pass

    def _resolve(self, message: dict) -> None:
        request_id = message.get("id")
        with self._pending_lock:
            future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return
        if message.get("ok"):
            future.set_result(message.get("result"))
        else:
            future.set_exception(RuntimeError(message.get("error") or "RPC error"))

    def close(self) -> None:
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


class PluginClient:
    """Клиентский API плагина: все обращения к backend идут через RPC."""

    def __init__(self, connection: JsonRpcConnection, plugin_id: str):
        self.connection = connection
        self.plugin_id = plugin_id
        self._l10n = _

    def translate(self, message: str, **kwargs) -> str:
        return self._l10n(message, **kwargs)

    def call(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> Any:
        return self.connection.request(method, params or {}, timeout=timeout)

    # --- Логи ---
    def log(self, level: str, message: str) -> None:
        self.connection.request("log", {"level": level, "message": message}, timeout=5)

    # --- Секреты ---
    def encrypt(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return self.call("encrypt", {"value": value})

    def decrypt(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return self.call("decrypt", {"value": value})

    # --- Устройства ---
    def get_device_by_external_id(self, external_id: str) -> Optional[DeviceDTO]:
        data = self.call("get_device_by_external_id", {"external_id": external_id})
        return DeviceDTO.model_validate(data) if data else None

    def get_plugin_devices(self) -> list[DeviceDTO]:
        data = self.call("get_plugin_devices") or []
        return [DeviceDTO.model_validate(item) for item in data]

    def update_device_meta(self, device_id: int, meta: dict) -> None:
        self.call("update_device_meta", {"device_id": device_id, "meta": meta})

    def save_network_interface(
        self,
        device_id: int,
        name: str = "wifi",
        mac: Optional[str] = None,
        ip: Optional[str] = None,
        mask: str = "",
        gw: str = "",
    ) -> None:
        self.call(
            "save_network_interface",
            {
                "device_id": device_id,
                "name": name,
                "mac": mac,
                "ip": ip,
                "mask": mask,
                "gw": gw,
            },
        )

    def set_online(self, external_id: str) -> bool:
        return bool(self.call("set_online", {"external_id": external_id}))

    def set_offline(self, external_id: str) -> bool:
        return bool(self.call("set_offline", {"external_id": external_id}))

    def update_sensor_value(self, sensor_id: int, value: Any) -> Any:
        return self.call("update_sensor_value", {"sensor_id": sensor_id, "value": value})

    def upsert_sensor(self, device_id: int, sensor: dict) -> Optional[dict]:
        return self.call("upsert_sensor", {"device_id": device_id, "sensor": sensor})

    def remove_sensors(
        self,
        device_id: int,
        capabilities: Optional[list[str]] = None,
        prefixes: Optional[list[str]] = None,
    ) -> int:
        return int(
            self.call(
                "remove_sensors",
                {
                    "device_id": device_id,
                    "capabilities": capabilities or [],
                    "prefixes": prefixes or [],
                },
            )
            or 0
        )
