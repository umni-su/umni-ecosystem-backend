import json
import os
import secrets
from datetime import date, datetime
from enum import Enum
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from services.plugins.manifest import SDK_DIR, PluginManifest


class PluginHostError(Exception):
    pass


def _json_default(value: Any) -> Any:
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


class HostConnection:
    """RPC-соединение backend <-> worker плагина."""

    def __init__(
        self,
        sock: socket.socket,
        request_handler: Callable[[str, Dict[str, Any]], Any],
        on_closed: Optional[Callable[[], None]] = None,
    ):
        self._sock = sock
        self._stream = sock.makefile("rwb")
        self._request_handler = request_handler
        self._on_closed = on_closed
        self._write_lock = threading.Lock()
        self._pending: Dict[int, Future] = {}
        self._pending_lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True, name="umni-host-rpc")
        self._reader.start()

    @property
    def closed(self) -> bool:
        return self._closed

    def _send(self, message: Dict[str, Any]) -> None:
        data = (json.dumps(message, ensure_ascii=False, default=_json_default) + "\n").encode("utf-8")
        with self._write_lock:
            if self._closed:
                raise ConnectionError("RPC connection closed")
            self._stream.write(data)
            self._stream.flush()

    def request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 30.0) -> Any:
        if self._closed:
            raise PluginHostError("RPC connection closed")
        future: Future = Future()
        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            self._pending[request_id] = future
        try:
            self._send(
                {
                    "type": "request",
                    "id": request_id,
                    "method": method,
                    "params": params or {},
                }
            )
            return future.result(timeout=timeout)
        except Exception:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise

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
                if message.get("type") == "response":
                    self._resolve(message)
                elif message.get("type") == "request":
                    threading.Thread(
                        target=self._handle_request,
                        args=(message,),
                        daemon=True,
                    ).start()
        except Exception:
            pass
        finally:
            was_closed = self._closed
            self._closed = True
            with self._pending_lock:
                for future in self._pending.values():
                    if not future.done():
                        future.set_exception(PluginHostError("Plugin worker connection closed"))
                self._pending.clear()
            if not was_closed and self._on_closed:
                try:
                    self._on_closed()
                except Exception:
                    pass

    def _handle_request(self, message: Dict[str, Any]) -> None:
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        try:
            result = self._request_handler(method, params)
            self._send({"type": "response", "id": request_id, "ok": True, "result": result})
        except Exception as e:
            try:
                self._send({"type": "response", "id": request_id, "ok": False, "error": str(e)})
            except Exception:
                pass

    def _resolve(self, message: Dict[str, Any]) -> None:
        request_id = message.get("id")
        with self._pending_lock:
            future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return
        if message.get("ok"):
            future.set_result(message.get("result"))
        else:
            future.set_exception(PluginHostError(message.get("error") or "RPC error"))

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
        try:
            self._stream.close()
        except Exception:
            pass


class PluginHost:
    """Отдельный процесс-воркер для одного плагина."""

    def __init__(
        self,
        plugin_db_id: int,
        plugin_name: str,
        plugin_dir: Path,
        manifest: PluginManifest,
        python_exe: Path,
        language: str,
        backend_handler: Callable[[int, str, Dict[str, Any]], Any],
        on_lost: Optional[Callable[[str, str], None]] = None,
    ):
        self.plugin_db_id = plugin_db_id
        self.plugin_name = plugin_name
        self.plugin_dir = Path(plugin_dir)
        self.manifest = manifest
        self.python_exe = Path(python_exe)
        self.language = language
        self.backend_handler = backend_handler
        self.on_lost = on_lost

        self._server: Optional[socket.socket] = None
        self._sock: Optional[socket.socket] = None
        self._connection: Optional[HostConnection] = None
        self._process: Optional[subprocess.Popen] = None
        self._token = secrets.token_hex(24)
        self._hello_event = threading.Event()
        self._hello_data: Optional[Dict[str, Any]] = None
        self._closing = False
        self._lost_reported = False
        self._output_tail: deque[str] = deque(maxlen=60)
        self._output_lock = threading.Lock()
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None

    def connect(self, timeout: float = 30.0) -> None:
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self._server.settimeout(timeout)
        port = self._server.getsockname()[1]

        env = os.environ.copy()
        env["PYTHONPATH"] = str(SDK_DIR)
        env["PYTHONUNBUFFERED"] = "1"

        command = [
            str(self.python_exe),
            "-m",
            "umni_plugin_sdk.worker",
            "--port",
            str(port),
            "--token",
            self._token,
            "--plugin-dir",
            str(self.plugin_dir),
            "--plugin-id",
            self.plugin_name,
            "--entry",
            self.manifest.entrypoint,
            "--language",
            self.language,
        ]
        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._process = subprocess.Popen(
            command,
            cwd=str(self.plugin_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        self._stdout_thread = threading.Thread(
            target=self._pump_output,
            args=(self._process.stdout, "stdout"),
            daemon=True,
            name=f"plugin-{self.plugin_name}-stdout",
        )
        self._stderr_thread = threading.Thread(
            target=self._pump_output,
            args=(self._process.stderr, "stderr"),
            daemon=True,
            name=f"plugin-{self.plugin_name}-stderr",
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

        try:
            sock, _addr = self._server.accept()
        except socket.timeout:
            self._terminate()
            raise PluginHostError(f"Плагин {self.plugin_name} не подключился вовремя: {self._tail()}")
        finally:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None

        sock.settimeout(None)
        self._sock = sock
        self._connection = HostConnection(sock, self._handle_request, self._on_connection_closed)

        deadline = time.monotonic() + timeout
        while not self._hello_event.wait(timeout=0.2):
            if time.monotonic() > deadline:
                self._terminate()
                raise PluginHostError(f"Плагин {self.plugin_name} не прошёл handshake: {self._tail()}")
            if self._process.poll() is not None:
                raise PluginHostError(f"Плагин {self.plugin_name} завершился при запуске: {self._tail()}")

    def start_plugin(self, config: Dict[str, Any]) -> None:
        self.call("start", {"config": config}, timeout=30.0)

    def resolve_schema(self, config: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        return self.call("get_schema", {"config": config}, timeout=30.0)

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 30.0) -> Any:
        if self._connection is None or self._connection.closed:
            raise PluginHostError(f"Плагин {self.plugin_name} не запущен")
        try:
            return self._connection.request(method, params, timeout=timeout)
        except PluginHostError:
            raise
        except Exception as e:
            raise PluginHostError(f"Ошибка вызова {method} плагина {self.plugin_name}: {e}")

    def is_alive(self) -> bool:
        return (
            self._process is not None
            and self._process.poll() is None
            and self._connection is not None
            and not self._connection.closed
        )

    def stop_plugin(self, timeout: float = 15.0) -> None:
        # Плановое выключение: обрыв соединения во время остановки — не «worker lost».
        self._closing = True
        if self._connection is not None and not self._connection.closed:
            try:
                self.call("stop", timeout=timeout)
            except Exception as e:
                Logger.warn(f"Plugin {self.plugin_name} stop error: {e}", LoggerType.PLUGINS)

    def close(self, timeout: float = 5.0) -> None:
        self._closing = True
        if self._connection is not None and not self._connection.closed:
            try:
                self._connection.request("shutdown", {}, timeout=min(2.0, timeout))
            except Exception:
                pass
        if self._connection is not None:
            self._connection.close()
        self._terminate(timeout=min(timeout, 5.0))

    def _terminate(self, timeout: float = 5.0) -> None:
        proc = self._process
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        try:
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass

    def _pump_output(self, pipe, stream_name: str) -> None:
        if pipe is None:
            return
        try:
            for line in pipe:
                text = line.rstrip("\r\n")
                if not text:
                    continue
                with self._output_lock:
                    self._output_tail.append(text)
                if stream_name == "stderr":
                    Logger.debug(f"[plugin:{self.plugin_name}] {text}", LoggerType.PLUGINS)
                else:
                    Logger.debug(f"[plugin:{self.plugin_name}] {text}", LoggerType.PLUGINS)
        except Exception:
            pass

    def _tail(self) -> str:
        with self._output_lock:
            return " | ".join(list(self._output_tail)[-15:])

    def _handle_request(self, method: str, params: Dict[str, Any]) -> Any:
        if method == "hello":
            if params.get("token") != self._token:
                raise PluginHostError("Invalid worker token")
            self._hello_data = params
            self._hello_event.set()
            return {"ok": True}
        return self.backend_handler(self.plugin_db_id, method, params)

    def _on_connection_closed(self) -> None:
        if self._closing or self._lost_reported:
            return
        self._lost_reported = True
        if self.on_lost is not None:
            try:
                rc = self._process.poll() if self._process is not None else None
                tail = self._tail()
                details = f"{tail} (exit={rc})" if tail else f"(exit={rc})"
                self.on_lost(self.plugin_name, details)
            except Exception:
                pass

    @property
    def schema(self) -> Optional[Dict[str, Any]]:
        return (self._hello_data or {}).get("schema")
