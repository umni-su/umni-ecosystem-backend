import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from .client import PluginClient
from .l10n import _, translate
from .models import DeviceDTO, DeviceScanDTO, SensorDTO
from .ui import UIEnhancedModel


class BasePluginConfig(UIEnhancedModel):
    """Базовый класс конфигурации плагина."""

    pass


class BasePlugin(ABC):
    """Базовый класс плагина UMNI SDK (api_version = 1)."""

    config_class: Type[BasePluginConfig] = BasePluginConfig
    plugin_name: Optional[str] = None
    is_core: bool = False
    plugin_dir: Optional[Path] = None

    def __init__(
        self,
        config: Optional[dict] = None,
        client: Optional[PluginClient] = None,
    ):
        self.client = client
        self._is_running = False
        self._worker_thread: Optional[threading.Thread] = None
        self._config_instance = self.config_class.model_validate(config or {})

    @property
    def config(self) -> BasePluginConfig:
        return self._config_instance

    @property
    def name(self) -> str:
        return self.plugin_name or "unknown"

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def directory(self) -> str:
        return "core" if self.is_core else "custom"

    @classmethod
    def translate(cls, message: str, **kwargs) -> str:
        return translate(message, **kwargs)

    def _(self, message: str, **kwargs) -> str:
        return translate(message, **kwargs)

    def get_current_language(self) -> str:
        from .l10n import _language

        return _language

    def get_ui_schema(self) -> Dict[str, Any]:
        return self.config_class().get_ui_schema()

    def get_widget_providers(self) -> List[Any]:
        return []

    @abstractmethod
    def execute(self, data: Dict[str, Any] = None) -> Any:
        pass

    def scan_devices(self) -> List[DeviceScanDTO]:
        return []

    def on_start(self, data: Dict[str, Any] = None):
        started = self._is_running
        self._is_running = True
        if not started:
            thread = threading.Thread(
                target=self._run_execute,
                args=(data,),
                daemon=True,
                name=f"{self.name}-execute",
            )
            self._worker_thread = thread
            thread.start()

    def _run_execute(self, data: Dict[str, Any] = None):
        try:
            self.execute(data)
        except Exception as e:
            if self.client:
                try:
                    self.client.log("error", f"{self.name}: execute failed: {e}")
                except Exception:
                    pass

    def on_stop(self):
        self._is_running = False

    def join_worker(self, timeout: float = 5.0) -> bool:
        thread = getattr(self, "_worker_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        return not (thread is not None and thread.is_alive())

    def on_config_update(self, new_config: Dict[str, Any]):
        self._config_instance = self.config_class.model_validate(new_config or {})

    def validate_config(self, config: Dict[str, Any]) -> bool:
        try:
            self.config_class.model_validate(config or {})
            return True
        except Exception:
            return False

    @abstractmethod
    def set_sensor_value(self, sensor: SensorDTO, value: Any) -> bool:
        pass

    def locate(self, external_id: str) -> bool:
        return False
