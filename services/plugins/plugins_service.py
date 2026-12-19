# Copyright (C) 2025 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import importlib.util
import shutil
import sys
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Type, Any

from typing_extensions import deprecated
from sqlmodel import select

from classes.configuration.configuration import EcosystemDatabaseConfiguration
from classes.crypto.crypto import Crypto
from classes.l10n.l10n import translator
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.thread.task_manager import TaskManager
from classes.widgets.registry import widget_registry
from database.session import write_session
from entities.plugin_entity import PluginEntity
from models.device_scan_model import DeviceScanModel
from models.plugin_model import PluginModel
from plugins.base_plugin import BasePlugin
from repositories.device_repository import DeviceRepository
from repositories.plugin_repository import PluginRepository
from services.base_service import BaseService
from services.plugins.catalog import CatalogService
from services.plugins.dto import serialize_sensor
from services.plugins.host import PluginHost, PluginHostError
from services.plugins.installer import (
    PluginInstallError,
    create_plugin_env,
    install_requirements,
    prepare_staging,
    requirements_hash,
    run_preflight,
    sha256_file,
    validate_plugin_tree,
    venv_python,
)
from services.plugins.manifest import (
    ManifestError,
    PluginManifest,
    check_api_version,
    load_manifest,
)
from services.plugins.sdk_bridge import SdkBridge


class PluginProxy:
    """Прокси плагина в основном процессе: все вызовы уходят воркеру по RPC."""

    def __init__(self, service: "PluginsService", name: str, host: PluginHost, db_id: int):
        self._service = service
        self.name = name
        self.plugin_name = name
        self._host = host
        self.db_id = db_id

    @property
    def is_running(self) -> bool:
        return self._host.is_alive()

    def scan_devices(self) -> List[DeviceScanModel]:
        raw = self._host.call("scan_devices", {}, timeout=180.0) or []
        result: List[DeviceScanModel] = []
        for item in raw:
            data = dict(item or {})
            data["plugin_id"] = self.db_id
            try:
                result.append(DeviceScanModel.model_validate(data))
            except Exception as e:
                Logger.err(f"Plugin {self.name}: invalid scan device: {e}", LoggerType.PLUGINS)
        return result

    def set_sensor_value(self, sensor: Any, value: Any) -> bool:
        try:
            sensor_data = serialize_sensor(sensor, include_device=True)
            return bool(
                self._host.call(
                    "set_sensor_value",
                    {"sensor": sensor_data, "value": value},
                    timeout=30.0,
                )
            )
        except Exception as e:
            Logger.err(f"Plugin {self.name} set_sensor_value error: {e}", LoggerType.PLUGINS)
            return False

    def locate(self, external_id: str) -> bool:
        try:
            return bool(self._host.call("locate", {"external_id": external_id}, timeout=90.0))
        except Exception as e:
            Logger.err(f"Plugin {self.name} locate error: {e}", LoggerType.PLUGINS)
            return False

    def cleanup_sensors(self) -> Dict[str, Any]:
        try:
            return self._host.call("cleanup_sensors", {}, timeout=180.0) or {"removed": 0}
        except Exception as e:
            Logger.err(f"Plugin {self.name} cleanup_sensors error: {e}", LoggerType.PLUGINS)
            return {"removed": 0, "error": str(e)}

    def execute(self, data: Dict[str, Any] = None) -> Any:
        try:
            return self._host.call("execute", {"data": data}, timeout=10.0)
        except Exception as e:
            Logger.err(f"Plugin {self.name} execute error: {e}", LoggerType.PLUGINS)
            return {"started": False, "error": str(e)}

    def get_widget_providers(self) -> List[Any]:
        return []


class PluginsService(BaseService):
    name = "plugins"
    title = 'Plugins service'
    description = 'Loads plugins and manages their worker processes'
    # Таймаут ожидания завершения рабочего потока плагина при остановке (сек)
    plugin_stop_timeout = 5.0
    # Остановка воркера может занимать дольше (опрос сети, мониторы Tuya и т.п.)
    worker_stop_timeout = 15.0

    def __init__(self, config: EcosystemDatabaseConfiguration):
        self.plugins_dir = Path(__file__).resolve().parents[2] / "plugins"
        self.core_dir = self.plugins_dir / "core"
        self.custom_dir = self.plugins_dir / "custom"
        self.envs_dir = self.plugins_dir / ".envs"
        self.staging_dir = self.plugins_dir / ".staging"
        self.backup_dir = self.plugins_dir / ".backup"
        self.cache_dir = self.plugins_dir / ".cache"
        self._plugins: Dict[str, Any] = {}
        self._plugin_classes: Dict[str, Type[BasePlugin]] = {}
        self._manifests: Dict[str, PluginManifest] = {}
        self._hosts: Dict[str, PluginHost] = {}
        self._plugin_envs: Dict[str, str] = {}
        self.task_manager: Optional[TaskManager] = None
        self._lock = threading.RLock()
        self.catalog = CatalogService(self.cache_dir)
        for directory in (
            self.custom_dir,
            self.envs_dir,
            self.staging_dir,
            self.backup_dir,
            self.cache_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        # BaseService запускает поток run() сразу, поэтому атрибуты должны быть готовы до super().__init__.
        super().__init__(config)

    def run(self):
        Logger.info("Starting Plugin Service", LoggerType.PLUGINS)
        self.task_manager = TaskManager(max_workers=5)
        self._load_all_plugins()
        self._start_active_plugins()
        Logger.info("Plugin Service started", LoggerType.PLUGINS)

    def stop(self):
        Logger.info("Stopping Plugin Service", LoggerType.PLUGINS)
        with self._lock:
            for plugin_name in list(self._plugins.keys()):
                self._stop_single_plugin(plugin_name, mark_status=True)
        if self.task_manager:
            self.task_manager.stop()
        Logger.info("Plugin Service stopped", LoggerType.PLUGINS)

    def restart(self):
        self.stop()
        self.run()

    def health(self) -> tuple[bool, str | None]:
        if not self.running:
            return False, 'Service is stopped'
        if self.task_manager is None or not self.task_manager.is_running:
            return False, 'Plugin task manager is not running'
        return True, None

    def metrics(self) -> dict:
        with self._lock:
            loaded = len(self._plugin_classes)
            manifests = len(self._manifests)
            running = sum(1 for plugin in self._plugins.values() if plugin.is_running)
            workers = sum(1 for host in self._hosts.values() if host.is_alive())
            active = len(self._plugins)

        try:
            plugins = PluginRepository.get_plugins()
            installed = len(plugins)
            errors = sum(1 for plugin in plugins if plugin.status == 'error')
        except Exception:
            installed = None
            errors = None

        return {
            'installed': installed,
            'loaded': loaded,
            'manifests': manifests,
            'active': active,
            'running': running,
            'worker_processes': workers,
            'errors': errors,
        }

    # ==================== ЗАГРУЗКА ====================

    def _load_all_plugins(self):
        core_dir = self.core_dir
        custom_dir = self.custom_dir
        if core_dir.exists():
            self._load_plugins_from_directory(core_dir, is_core=True)
        else:
            Logger.warn("Core plugins directory missing!", LoggerType.PLUGINS)
        custom_dir.mkdir(parents=True, exist_ok=True)
        self._scan_custom_manifests()
        self._sync_with_database()

    def _scan_custom_manifests(self):
        self._manifests.clear()
        for plugin_dir in sorted(self.custom_dir.iterdir()):
            if not plugin_dir.is_dir() or plugin_dir.name.startswith("."):
                continue
            try:
                manifest = load_manifest(plugin_dir)
                check_api_version(manifest)
                if manifest.id != plugin_dir.name:
                    raise ManifestError(
                        f"id '{manifest.id}' не совпадает с именем папки '{plugin_dir.name}'"
                    )
                entry_module = manifest.entrypoint.split(":", 1)[0]
                entry_path = plugin_dir / entry_module
                if not entry_path.is_file():
                    raise ManifestError(f"Не найден entrypoint: {entry_module}")
                self._manifests[plugin_dir.name] = manifest
                l10n_dir = plugin_dir / "l10n"
                if l10n_dir.exists():
                    try:
                        translator.add_plugin_translations(plugin_dir.name, l10n_dir)
                    except Exception:
                        pass
            except Exception as e:
                Logger.warn(f"Plugin {plugin_dir.name} skipped: {e}", LoggerType.PLUGINS)

    def _load_plugins_from_directory(self, directory: Path, is_core: bool):
        for plugin_dir in directory.iterdir():
            if plugin_dir.is_dir() and not plugin_dir.name.startswith("."):
                self.load_single_plugin(plugin_dir, is_core=is_core)

    def load_single_plugin(self, plugin_dir: Path, is_core: bool):
        """Загрузка legacy-плагина ядра в основном процессе."""
        plugin_name = plugin_dir.name
        plugin_file = plugin_dir / f"{plugin_name}_plugin.py"
        if not plugin_file.exists():
            Logger.warn(f"Plugin file not found: {plugin_file}", LoggerType.PLUGINS)
            return
        try:
            spec = importlib.util.spec_from_file_location(plugin_name, plugin_file)
            if spec is None or spec.loader is None:
                return
            module = importlib.util.module_from_spec(spec)
            sys.modules[plugin_name] = module
            spec.loader.exec_module(module)
            plugin_class_name = "".join(s.capitalize() for s in plugin_name.split("_")) + "Plugin"
            plugin_class = getattr(module, plugin_class_name, None)
            plugin_locale_dir = plugin_dir / "l10n"
            if plugin_locale_dir.exists():
                translator.add_plugin_translations(plugin_name, plugin_locale_dir)
            if plugin_class and issubclass(plugin_class, BasePlugin):
                plugin_class.plugin_name = plugin_name
                plugin_class.is_core = is_core
                config_file = plugin_dir / f"{plugin_name}_config.json"
                if config_file.exists():
                    plugin_class.load_config(config_file)
                self._plugin_classes[plugin_name] = plugin_class
                Logger.info(f"Core plugin {plugin_name} loaded", LoggerType.PLUGINS)
            else:
                Logger.err(f"Plugin class {plugin_class_name} not found for {plugin_name}", LoggerType.PLUGINS)
        except Exception as e:
            Logger.err(f"Error loading plugin {plugin_name}: {e}", LoggerType.PLUGINS)

    def _sync_with_database(self):
        with write_session() as session:
            db_plugins = session.exec(select(PluginEntity)).all()
            by_name = {p.name: p for p in db_plugins}

            for plugin_name, plugin_class in self._plugin_classes.items():
                config_model = plugin_class.plugin_config_model
                entity = by_name.get(plugin_name)
                if entity is None:
                    entity = PluginEntity(
                        name=plugin_name,
                        display_name=config_model.display_name,
                        description=config_model.description,
                        version=config_model.version,
                        url=config_model.url,
                        author=config_model.author,
                        active=plugin_class.is_core,
                        is_core=plugin_class.is_core,
                        status="stopped",
                        installed=True,
                        source="core",
                        api_version=None,
                    )
                    session.add(entity)
                else:
                    entity.display_name = config_model.display_name
                    entity.description = config_model.description
                    entity.version = config_model.version
                    entity.url = config_model.url
                    entity.author = config_model.author
                    entity.is_core = plugin_class.is_core
                    entity.installed = True
                    entity.source = "core"
                    session.add(entity)

            for plugin_name, manifest in self._manifests.items():
                entity = by_name.get(plugin_name)
                if entity is None:
                    entity = PluginEntity(
                        name=plugin_name,
                        display_name=manifest.display_name,
                        description=manifest.description,
                        version=manifest.version,
                        url=manifest.url or manifest.homepage,
                        author=manifest.author,
                        active=False,
                        is_core=False,
                        status="stopped",
                        installed=True,
                        source="local",
                        api_version=manifest.api_version,
                    )
                    session.add(entity)
                    by_name[plugin_name] = entity
                else:
                    entity.display_name = manifest.display_name
                    entity.description = manifest.description
                    entity.version = manifest.version
                    entity.url = manifest.url or manifest.homepage
                    entity.author = manifest.author
                    entity.is_core = False
                    entity.installed = True
                    entity.api_version = manifest.api_version
                    if not entity.source:
                        entity.source = "local"
                    if entity.status == "not_installed":
                        entity.status = "stopped"
                    session.add(entity)

            for entity in db_plugins:
                if entity.is_core:
                    continue
                if entity.name not in self._manifests:
                    if entity.installed or entity.active:
                        entity.installed = False
                        entity.active = False
                        entity.status = "not_installed"
                        entity.error_message = None
                        session.add(entity)

    def _start_active_plugins(self):
        with write_session() as session:
            active_names = [
                p.name for p in session.exec(
                    select(PluginEntity).where(PluginEntity.active == True)
                ).all()
            ]
        for plugin_name in active_names:
            if plugin_name in self._plugin_classes or plugin_name in self._manifests:
                self._start_single_plugin(plugin_name)

    # ==================== ЗАПУСК/ОСТАНОВКА ====================

    def _start_single_plugin(self, plugin_name: str) -> bool:
        with self._lock:
            try:
                if plugin_name in self._plugin_classes:
                    return self._start_legacy_plugin(plugin_name)
                return self._start_worker_plugin(plugin_name)
            except Exception as e:
                error_msg = f"{type(e).__name__}: {e}"
                Logger.err(f"Error starting plugin {plugin_name}: {error_msg}", LoggerType.PLUGINS)
                self._mark_plugin_error(plugin_name, error_msg)
                return False

    def _start_legacy_plugin(self, plugin_name: str) -> bool:
        if plugin_name in self._plugins:
            return True
        with write_session() as session:
            plugin_entity = session.exec(
                select(PluginEntity).where(PluginEntity.name == plugin_name)
            ).first()
            if not plugin_entity:
                return False
            plugin_model = PluginModel.model_validate(plugin_entity)
        try:
            plugin_instance = self._plugin_classes[plugin_name](plugin_model)
            plugin_instance.on_start()
            self._plugins[plugin_name] = plugin_instance
            try:
                widget_registry.register_plugin(plugin_name, plugin_instance)
            except Exception as e:
                Logger.err(f"Error registering widgets for {plugin_name}: {e}", LoggerType.PLUGINS)
            self._update_db_state(plugin_name, status="running", error_message=None)
            return True
        except Exception as e:
            self._mark_plugin_error(plugin_name, str(e))
            return False

    def _start_worker_plugin(self, plugin_name: str) -> bool:
        if plugin_name in self._plugins and getattr(self._plugins[plugin_name], "is_running", False):
            return True
        manifest = self._manifests.get(plugin_name)
        plugin_dir = self.custom_dir / plugin_name
        if manifest is None:
            manifest = load_manifest(plugin_dir)
            check_api_version(manifest)
            self._manifests[plugin_name] = manifest
        if not plugin_dir.is_dir():
            raise PluginInstallError("Папка плагина не найдена")
        with write_session() as session:
            entity = session.exec(
                select(PluginEntity).where(PluginEntity.name == plugin_name)
            ).first()
            if not entity:
                raise PluginInstallError("Плагин не зарегистрирован в базе данных")
            if not entity.installed:
                raise PluginInstallError("Плагин не установлен")
            db_id = entity.id
            config = entity.config or {}
        python_exe = self._ensure_plugin_env(plugin_name, plugin_dir, manifest)
        host = PluginHost(
            plugin_db_id=db_id,
            plugin_name=plugin_name,
            plugin_dir=plugin_dir,
            manifest=manifest,
            python_exe=python_exe,
            language=translator.get_default_lang(),
            backend_handler=SdkBridge.handle,
            on_lost=None,
        )
        # Привязываем колбэк к конкретному экземпляру host
        host.on_lost = lambda name, tail, h=host: self._on_worker_lost(name, h, tail)
        try:
            host.connect(timeout=30.0)
            self._hosts[plugin_name] = host
            host.start_plugin(self._decrypt_config(config))
            self._plugins[plugin_name] = PluginProxy(self, plugin_name, host, db_id)
            self._update_db_state(plugin_name, status="running", error_message=None)
            Logger.info(f"Plugin {plugin_name} started in worker process", LoggerType.PLUGINS)
            return True
        except Exception:
            try:
                host.close(timeout=2.0)
            except Exception:
                pass
            self._hosts.pop(plugin_name, None)
            raise

    def _ensure_plugin_env(self, plugin_name: str, plugin_dir: Path, manifest: PluginManifest) -> Path:
        env_dir = self.envs_dir / plugin_name
        python_exe = venv_python(env_dir)
        if not python_exe.is_file():
            Logger.info(f"Creating environment for plugin {plugin_name}", LoggerType.PLUGINS)
            python_exe = create_plugin_env(env_dir)
            install_requirements(python_exe, plugin_dir, manifest)
        return python_exe

    def _stop_single_plugin(self, plugin_name: str, mark_status: bool = True) -> bool:
        with self._lock:
            try:
                if plugin_name in self._plugin_classes and plugin_name in self._plugins:
                    plugin_instance = self._plugins.get(plugin_name)
                    if plugin_instance is not None:
                        plugin_instance.on_stop()
                        widget_registry.unregister_plugin(plugin_name)
                        join_worker = getattr(plugin_instance, "join_worker", None)
                        if callable(join_worker):
                            join_worker(timeout=self.plugin_stop_timeout)
                        del self._plugins[plugin_name]
                elif plugin_name in self._plugins or plugin_name in self._hosts:
                    host = self._hosts.pop(plugin_name, None)
                    self._plugins.pop(plugin_name, None)
                    widget_registry.unregister_plugin(plugin_name)
                    if host is not None:
                        try:
                            host.stop_plugin(timeout=self.worker_stop_timeout)
                        finally:
                            host.close(timeout=self.plugin_stop_timeout)
                if mark_status:
                    plugin = PluginRepository.get_plugin_by_name(plugin_name)
                    if plugin:
                        with write_session() as session:
                            entity = session.exec(
                                select(PluginEntity).where(PluginEntity.name == plugin_name)
                            ).first()
                            if entity:
                                entity.status = "stopped" if entity.installed else "not_installed"
                                session.add(entity)
                return True
            except Exception as e:
                Logger.err(f"Error stopping plugin {plugin_name}: {e}", LoggerType.PLUGINS)
                return False

    def _on_worker_lost(self, plugin_name: str, host: Optional[PluginHost], tail: str):
        with self._lock:
            current = self._hosts.get(plugin_name)
            if current is None or (host is not None and current is not host):
                return
            self._hosts.pop(plugin_name, None)
            self._plugins.pop(plugin_name, None)
            widget_registry.unregister_plugin(plugin_name)
        message = f"Процесс плагина завершился неожиданно: {tail[:1000]}"
        Logger.err(f"Plugin {plugin_name} worker lost: {tail}", LoggerType.PLUGINS)
        self._mark_plugin_error(plugin_name, message)
        try:
            if host is not None:
                host.close(timeout=1.0)
        except Exception:
            pass

    def _mark_plugin_error(self, plugin_name: str, error_message: str):
        try:
            with write_session() as session:
                entity = session.exec(
                    select(PluginEntity).where(PluginEntity.name == plugin_name)
                ).first()
                if entity:
                    entity.status = "error"
                    entity.error_message = error_message
                    entity.active = False
                    session.add(entity)
        except Exception as e:
            Logger.err(f"Failed to mark plugin {plugin_name} error: {e}", LoggerType.PLUGINS)

    def _update_db_state(self, plugin_name: str, **fields):
        with write_session() as session:
            entity = session.exec(
                select(PluginEntity).where(PluginEntity.name == plugin_name)
            ).first()
            if entity:
                for key, value in fields.items():
                    if hasattr(entity, key):
                        setattr(entity, key, value)
                session.add(entity)

    # ==================== ПУБЛИЧНЫЕ МЕТОДЫ ====================

    def get_plugin_status(self, plugin_name: str) -> Optional[Dict]:
        if plugin_name in self._plugins:
            plugin = self._plugins[plugin_name]
            return {
                "name": plugin_name,
                "is_running": plugin.is_running,
                "status": "running" if plugin.is_running else "stopped",
            }
        if plugin_name in self._plugin_classes or plugin_name in self._manifests:
            return {"name": plugin_name, "is_running": False, "status": "stopped"}
        return None

    def get_plugins_list(self) -> List[Dict[str, Any]]:
        result = []
        for plugin in PluginRepository.get_plugins():
            data = plugin.model_dump()
            runtime = self._plugins.get(plugin.name)
            data["loaded"] = plugin.name in self._plugin_classes or plugin.name in self._manifests
            data["is_running"] = bool(runtime and runtime.is_running)
            result.append(data)
        return result

    def remove_plugin(self, plugin_name: str) -> bool:
        with self._lock:
            try:
                if plugin_name in self._plugins:
                    self._stop_single_plugin(plugin_name, mark_status=False)
                self._plugin_classes.pop(plugin_name, None)
                self._manifests.pop(plugin_name, None)
                self._plugin_envs.pop(plugin_name, None)
                widget_registry.unregister_plugin(plugin_name)
                return True
            except Exception as e:
                Logger.err(f"Error removing plugin {plugin_name}: {e}", LoggerType.PLUGINS)
                return False

    def refresh_plugin(self, plugin_name: str) -> bool:
        with self._lock:
            try:
                was_running = plugin_name in self._plugins and getattr(
                    self._plugins[plugin_name], "is_running", False
                )
                if was_running:
                    self._stop_single_plugin(plugin_name, mark_status=False)
                if plugin_name in self._plugin_classes:
                    plugin_dir = self.core_dir / plugin_name
                    self._plugin_classes.pop(plugin_name, None)
                    self.load_single_plugin(plugin_dir, True)
                else:
                    manifest = load_manifest(self.custom_dir / plugin_name)
                    check_api_version(manifest)
                    self._manifests[plugin_name] = manifest
                if was_running:
                    return self._start_single_plugin(plugin_name)
                return True
            except Exception as e:
                Logger.err(f"Error refreshing plugin {plugin_name}: {e}", LoggerType.PLUGINS)
                return False

    def refresh_plugin_in_thread(self, plugin_name: str) -> bool:
        thread = threading.Thread(
            target=self.refresh_plugin,
            args=(plugin_name,),
            daemon=True,
            name=f"plugin-refresh-{plugin_name}",
        )
        thread.start()
        return True

    def update_plugin_config(self, plugin_name: str, new_config: Dict[str, Any]) -> bool:
        try:
            with write_session() as session:
                entity = session.exec(
                    select(PluginEntity).where(PluginEntity.name == plugin_name)
                ).first()
                if not entity:
                    return False
                current_config = entity.config or {}
            processed = self._process_sensitive_fields(plugin_name, new_config or {}, current_config)
            if not self._validate_config(plugin_name, processed):
                Logger.err(f"Plugin {plugin_name} config validation failed", LoggerType.PLUGINS)
                return False
            with write_session() as session:
                entity = session.exec(
                    select(PluginEntity).where(PluginEntity.name == plugin_name)
                ).first()
                if not entity:
                    return False
                entity.config = processed
                session.add(entity)
            return self.refresh_plugin_in_thread(plugin_name)
        except Exception as e:
            Logger.err(f"Error updating plugin config {plugin_name}: {e}", LoggerType.PLUGINS)
            return False

    def _get_schema_for(self, plugin_name: str, config: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        try:
            if plugin_name in self._plugin_classes:
                plugin_class = self._plugin_classes[plugin_name]
                if config:
                    return plugin_class.config_class.model_validate(config).get_ui_schema()
                return plugin_class.config_class().get_ui_schema()
            host = self._hosts.get(plugin_name)
            if host is not None and host.is_alive():
                return host.resolve_schema(config)
            manifest = self._manifests.get(plugin_name)
            if manifest is None:
                return None
            plugin_dir = self.custom_dir / plugin_name
            if not plugin_dir.is_dir():
                return None
            python_exe = self._ensure_plugin_env(plugin_name, plugin_dir, manifest)
            temp_host = PluginHost(
                plugin_db_id=0,
                plugin_name=plugin_name,
                plugin_dir=plugin_dir,
                manifest=manifest,
                python_exe=python_exe,
                language=translator.get_default_lang(),
                backend_handler=SdkBridge.handle,
            )
            try:
                temp_host.connect(timeout=20.0)
                return temp_host.resolve_schema(config)
            finally:
                temp_host.close(timeout=2.0)
        except Exception as e:
            Logger.err(f"Error getting schema for plugin {plugin_name}: {e}", LoggerType.PLUGINS)
            return None

    def _process_sensitive_fields(
        self,
        plugin_name: str,
        new_config: dict,
        current_config: dict,
    ) -> dict:
        result = dict(new_config)
        schema = self._get_schema_for(plugin_name, current_config) or {}
        fields = schema.get("fields") or {}
        for field_name, field in fields.items():
            if not field.get("is_sensitive"):
                continue
            if field_name not in new_config:
                continue
            new_value = new_config.get(field_name)
            current_value = current_config.get(field_name)
            if isinstance(new_value, str) and isinstance(current_value, str) and (
                new_value == "********" or new_value == current_value
            ):
                result[field_name] = current_value
            elif isinstance(new_value, str) and new_value and not new_value.startswith("gAAAAA"):
                result[field_name] = Crypto.encrypt(new_value)
            elif new_value is None and current_value is not None:
                result.pop(field_name, None)
        return result

    def _validate_config(self, plugin_name: str, config: Dict[str, Any]) -> bool:
        try:
            if plugin_name in self._plugin_classes:
                plugin_class = self._plugin_classes[plugin_name]
                plugin_class.config_class.model_validate(config or {})
                return True
            host = self._hosts.get(plugin_name)
            if host is not None and host.is_alive():
                result = host.call("validate_config", {"config": config or {}}, timeout=20.0)
                return bool(result.get("ok")) if isinstance(result, dict) else bool(result)
            manifest = self._manifests.get(plugin_name)
            plugin_dir = self.custom_dir / plugin_name
            if manifest is None or not plugin_dir.is_dir():
                return True
            python_exe = self._ensure_plugin_env(plugin_name, plugin_dir, manifest)
            temp_host = PluginHost(
                plugin_db_id=0,
                plugin_name=plugin_name,
                plugin_dir=plugin_dir,
                manifest=manifest,
                python_exe=python_exe,
                language=translator.get_default_lang(),
                backend_handler=SdkBridge.handle,
            )
            try:
                temp_host.connect(timeout=20.0)
                result = temp_host.call("validate_config", {"config": config or {}}, timeout=20.0)
                return bool(result.get("ok")) if isinstance(result, dict) else bool(result)
            finally:
                temp_host.close(timeout=2.0)
        except Exception as e:
            Logger.err(f"Config validation error for {plugin_name}: {e}", LoggerType.PLUGINS)
            return False

    def toggle_plugin(self, plugin_name: str, active: bool) -> bool:
        with self._lock:
            try:
                plugin = PluginRepository.get_plugin_by_name(plugin_name)
                if not plugin:
                    return False
                if active and not plugin.installed:
                    return False
                if active:
                    if not self._start_single_plugin(plugin_name):
                        self._update_db_state(plugin_name, active=False)
                        return False
                    self._update_db_state(plugin_name, active=True)
                    return True
                self._update_db_state(plugin_name, active=False)
                self._stop_single_plugin(plugin_name, mark_status=True)
                return True
            except Exception as e:
                Logger.err(f"Error toggling plugin {plugin_name}: {e}", LoggerType.PLUGINS)
                return False

    @deprecated("This method will be deprecated")
    def execute_plugin(self, plugin_name: str, data: Dict[str, Any] = None) -> Any:
        if plugin_name not in self._plugins:
            raise ValueError(f"Plugin {plugin_name} is not running")
        plugin_instance = self._plugins[plugin_name]
        if plugin_name in self._plugin_classes and self.task_manager:
            return self.task_manager.submit(plugin_instance.execute, data=data)
        return plugin_instance.execute(data)

    def get_plugin_by_name(self, plugin_name: str):
        return self._plugins.get(plugin_name)

    def get_plugin_details(self, plugin_name: str) -> Optional[Dict[str, Any]]:
        for plugin in self.get_plugins_list():
            if plugin["name"] == plugin_name:
                return plugin
        return None

    def get_plugin_config_schema(self, plugin_name: str) -> Optional[Dict[str, Any]]:
        plugin = PluginRepository.get_plugin_by_name(plugin_name)
        config = plugin.config if plugin else None
        return self._get_schema_for(plugin_name, config)

    def reload_all_plugins(self) -> Dict[str, bool]:
        results = {}
        for plugin_name in list(self._plugins.keys()):
            self._stop_single_plugin(plugin_name, mark_status=False)
        for plugin_name in list(self._plugin_classes.keys()) + list(self._manifests.keys()):
            results[plugin_name] = self.refresh_plugin(plugin_name)
        return results

    # ==================== УСТАНОВКА / УДАЛЕНИЕ ====================

    def _decrypt_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(config, dict):
            return {}
        result = {}
        for key, value in config.items():
            if isinstance(value, str) and value.startswith("gAAAAA"):
                try:
                    result[key] = Crypto.decrypt(value)
                    continue
                except Exception:
                    pass
            result[key] = value
        return result

    def install_from_zip(
        self,
        zip_path: Path,
        source: str = "local",
        source_url: Optional[str] = None,
        expected_sha256: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        zip_path = Path(zip_path)
        if expected_sha256:
            actual = sha256_file(zip_path)
            if actual.lower() != expected_sha256.lower():
                raise PluginInstallError("Контрольная сумма архива не совпадает")
        work_id = uuid.uuid4().hex
        work_dir = self.staging_dir / work_id
        new_env_dir = self.envs_dir / f"{work_id}.new"
        backup_dir_path: Optional[Path] = None
        backup_env_path: Optional[Path] = None
        old_entity_snapshot: Optional[Dict[str, Any]] = None
        old_manifest: Optional[PluginManifest] = None
        moved_new = False
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            plugin_root, manifest = prepare_staging(zip_path, work_dir)
            name = manifest.id
            if (self.core_dir / name).exists() or name in self._plugin_classes:
                raise PluginInstallError(f"Имя '{name}' занято core-плагином")
            existing = PluginRepository.get_plugin_by_name(name)
            if existing and existing.is_core:
                raise PluginInstallError(f"Плагин '{name}' является core-плагином")

            python_exe = create_plugin_env(new_env_dir)
            install_requirements(python_exe, plugin_root, manifest)
            run_preflight(
                python_exe,
                plugin_root,
                manifest,
                language=language or translator.get_default_lang(),
            )
            new_req_hash = requirements_hash(plugin_root, manifest)

            with self._lock:
                existing = PluginRepository.get_plugin_by_name(name)
                old_entity_snapshot = existing.model_dump() if existing else None
                old_manifest = self._manifests.get(name)
                was_running = name in self._plugins and getattr(
                    self._plugins[name], "is_running", False
                )
                keep_active = bool(existing and existing.installed and existing.active)
                if was_running or name in self._plugins or name in self._hosts:
                    self._stop_single_plugin(name, mark_status=False)

                target_dir = self.custom_dir / name
                if target_dir.exists():
                    backup_dir_path = self.backup_dir / f"{name}-{work_id}"
                    shutil.move(str(target_dir), str(backup_dir_path))
                old_env_dir = self.envs_dir / name
                if old_env_dir.exists():
                    backup_env_path = self.envs_dir / f"{name}.old-{work_id}"
                    shutil.move(str(old_env_dir), str(backup_env_path))
                try:
                    shutil.move(str(plugin_root), str(target_dir))
                    moved_new = True
                    shutil.move(str(new_env_dir), str(old_env_dir))
                except Exception:
                    if moved_new and target_dir.exists():
                        shutil.rmtree(target_dir, ignore_errors=True)
                    if backup_dir_path and backup_dir_path.exists():
                        shutil.move(str(backup_dir_path), str(target_dir))
                    if backup_env_path and backup_env_path.exists():
                        shutil.move(str(backup_env_path), str(old_env_dir))
                    raise

                with write_session() as session:
                    entity = session.exec(
                        select(PluginEntity).where(PluginEntity.name == name)
                    ).first()
                    if entity is None:
                        entity = PluginEntity(
                            name=name,
                            display_name=manifest.display_name,
                            description=manifest.description,
                            version=manifest.version,
                            url=manifest.url or manifest.homepage,
                            author=manifest.author,
                            active=False,
                            is_core=False,
                            status="stopped",
                            installed=True,
                            source=source,
                            source_url=source_url,
                            api_version=manifest.api_version,
                            requirements_hash=new_req_hash,
                        )
                        session.add(entity)
                    else:
                        entity.display_name = manifest.display_name
                        entity.description = manifest.description
                        entity.version = manifest.version
                        entity.url = manifest.url or manifest.homepage
                        entity.author = manifest.author
                        entity.is_core = False
                        entity.installed = True
                        entity.source = source
                        entity.source_url = source_url
                        entity.api_version = manifest.api_version
                        entity.requirements_hash = new_req_hash
                        entity.active = keep_active
                        entity.status = "stopped"
                        entity.error_message = None
                        session.add(entity)
                self._manifests[name] = manifest

                if keep_active:
                    if not self._start_single_plugin(name):
                        # Откатываем обновление активного плагина.
                        error = PluginRepository.get_plugin_by_name(name)
                        error_msg = error.error_message if error else "failed to start"
                        try:
                            self._hosts.pop(name, None)
                            self._plugins.pop(name, None)
                            if target_dir.exists():
                                shutil.rmtree(target_dir, ignore_errors=True)
                            if backup_dir_path and backup_dir_path.exists():
                                shutil.move(str(backup_dir_path), str(target_dir))
                            new_env = self.envs_dir / name
                            if new_env.exists():
                                shutil.rmtree(new_env, ignore_errors=True)
                            if backup_env_path and backup_env_path.exists():
                                shutil.move(str(backup_env_path), str(old_env_dir))
                            if old_manifest:
                                self._manifests[name] = old_manifest
                            else:
                                self._manifests.pop(name, None)
                            with write_session() as session:
                                entity = session.exec(
                                    select(PluginEntity).where(PluginEntity.name == name)
                                ).first()
                                if old_entity_snapshot is None:
                                    if entity:
                                        session.delete(entity)
                                elif entity:
                                    for key, value in old_entity_snapshot.items():
                                        if key in ("id",):
                                            continue
                                        if hasattr(entity, key):
                                            setattr(entity, key, value)
                                    session.add(entity)
                            if was_running:
                                self._start_single_plugin(name)
                        except Exception as rollback_error:
                            Logger.err(f"Rollback error for {name}: {rollback_error}", LoggerType.PLUGINS)
                        raise PluginInstallError(f"Плагин не запустился: {error_msg}")

                # Успех: чистим бэкапы
                if backup_dir_path and backup_dir_path.exists():
                    shutil.rmtree(backup_dir_path, ignore_errors=True)
                if backup_env_path and backup_env_path.exists():
                    shutil.rmtree(backup_env_path, ignore_errors=True)
                Logger.info(f"Plugin {name} {manifest.version} installed ({source})", LoggerType.PLUGINS)
                return {
                    "name": name,
                    "version": manifest.version,
                    "display_name": manifest.display_name,
                    "source": source,
                    "api_version": manifest.api_version,
                }
        except PluginInstallError:
            raise
        except Exception as e:
            raise PluginInstallError(str(e))
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            if new_env_dir.exists():
                shutil.rmtree(new_env_dir, ignore_errors=True)

    def install_from_catalog(self, plugin_id: str, version: Optional[str] = None) -> Dict[str, Any]:
        plugin, selected = self.catalog.find_plugin(plugin_id, version)
        download_dir = self.staging_dir / "downloads"
        download_dir.mkdir(parents=True, exist_ok=True)
        zip_path = download_dir / f"{plugin.id}-{selected.version}-{uuid.uuid4().hex}.zip"
        try:
            self.catalog.download(selected, zip_path)
            return self.install_from_zip(
                zip_path,
                source="store",
                source_url=selected.download_url,
                expected_sha256=selected.sha256,
            )
        finally:
            try:
                zip_path.unlink(missing_ok=True)
            except Exception:
                pass

    def install_plugin(self, plugin_name: str, force: bool = False) -> bool:
        """Переустановка локального плагина из папки custom."""
        with self._lock:
            try:
                plugin_dir = self.custom_dir / plugin_name
                if not plugin_dir.is_dir():
                    Logger.err(f"Plugin directory not found: {plugin_dir}", LoggerType.PLUGINS)
                    return False
                manifest = load_manifest(plugin_dir)
                check_api_version(manifest)
                if manifest.id != plugin_name:
                    raise PluginInstallError("id плагина не совпадает с именем папки")
                validate_plugin_tree(plugin_dir, manifest)
                if force:
                    env_dir = self.envs_dir / plugin_name
                    if env_dir.exists():
                        shutil.rmtree(env_dir, ignore_errors=True)
                python_exe = self._ensure_plugin_env(plugin_name, plugin_dir, manifest)
                run_preflight(python_exe, plugin_dir, manifest, language=translator.get_default_lang())
                was_running = plugin_name in self._plugins and getattr(
                    self._plugins[plugin_name], "is_running", False
                )
                if was_running or plugin_name in self._hosts:
                    self._stop_single_plugin(plugin_name, mark_status=False)
                self._manifests[plugin_name] = manifest
                req_hash = requirements_hash(plugin_dir, manifest)
                with write_session() as session:
                    entity = session.exec(
                        select(PluginEntity).where(PluginEntity.name == plugin_name)
                    ).first()
                    if entity is None:
                        entity = PluginEntity(
                            name=plugin_name,
                            display_name=manifest.display_name,
                            description=manifest.description,
                            version=manifest.version,
                            url=manifest.url or manifest.homepage,
                            author=manifest.author,
                            active=False,
                            is_core=False,
                            status="stopped",
                            installed=True,
                            source="local",
                            api_version=manifest.api_version,
                            requirements_hash=req_hash,
                        )
                        session.add(entity)
                    else:
                        entity.display_name = manifest.display_name
                        entity.description = manifest.description
                        entity.version = manifest.version
                        entity.url = manifest.url or manifest.homepage
                        entity.author = manifest.author
                        entity.installed = True
                        entity.is_core = False
                        entity.api_version = manifest.api_version
                        entity.requirements_hash = req_hash
                        entity.status = "stopped"
                        entity.error_message = None
                        session.add(entity)
                if was_running:
                    self._start_single_plugin(plugin_name)
                Logger.info(f"Plugin {plugin_name} reinstalled (force={force})", LoggerType.PLUGINS)
                return True
            except Exception as e:
                Logger.err(f"Error installing plugin {plugin_name}: {e}", LoggerType.PLUGINS)
                return False

    def uninstall_plugin(self, plugin_name: str, purge: bool = False) -> bool:
        with self._lock:
            plugin = PluginRepository.get_plugin_by_name(plugin_name)
            if not plugin:
                raise PluginInstallError("Плагин не найден")
            if plugin.is_core or plugin_name in self._plugin_classes:
                raise PluginInstallError("Core-плагины нельзя удалять")
            if purge:
                devices = DeviceRepository.get_device_by_plugin_id(plugin.id) or []
                if devices:
                    raise PluginInstallError(
                        "Нельзя удалить плагин и все данные: к нему привязаны устройства. "
                        "Сначала отключите правила и удалите связанные устройства."
                    )
            if plugin_name in self._plugins or plugin_name in self._hosts:
                self._stop_single_plugin(plugin_name, mark_status=False)
            plugin_dir = self.custom_dir / plugin_name
            if plugin_dir.exists():
                shutil.rmtree(plugin_dir, ignore_errors=True)
            env_dir = self.envs_dir / plugin_name
            if env_dir.exists():
                shutil.rmtree(env_dir, ignore_errors=True)
            self._manifests.pop(plugin_name, None)
            self._plugin_classes.pop(plugin_name, None)
            self._plugin_envs.pop(plugin_name, None)
            widget_registry.unregister_plugin(plugin_name)
            if purge:
                with write_session() as session:
                    entity = session.exec(
                        select(PluginEntity).where(PluginEntity.name == plugin_name)
                    ).first()
                    if entity:
                        session.delete(entity)
            else:
                with write_session() as session:
                    entity = session.exec(
                        select(PluginEntity).where(PluginEntity.name == plugin_name)
                    ).first()
                    if entity:
                        entity.installed = False
                        entity.active = False
                        entity.status = "not_installed"
                        entity.error_message = None
                        session.add(entity)
            Logger.info(
                f"Plugin {plugin_name} uninstalled ({'purge' if purge else 'keep data'})",
                LoggerType.PLUGINS,
            )
            return True

    def get_available_plugins(self) -> List[Dict[str, Any]]:
        result = []
        if not self.custom_dir.exists():
            return result
        for plugin_dir in self.custom_dir.iterdir():
            if not plugin_dir.is_dir() or plugin_dir.name.startswith("."):
                continue
            existing = PluginRepository.get_plugin_by_name(plugin_dir.name)
            if existing and existing.installed:
                continue
            try:
                manifest = load_manifest(plugin_dir)
            except Exception:
                continue
            result.append(
                {
                    "name": manifest.id,
                    "display_name": manifest.display_name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "author": manifest.author,
                    "path": str(plugin_dir),
                    "can_install": True,
                }
            )
        return result

    def download_install_plugin(self, url: str) -> bool:
        """Установка плагина по прямой ссылке на ZIP."""
        import urllib.request
        import uuid as _uuid
        download_dir = self.staging_dir / "downloads"
        download_dir.mkdir(parents=True, exist_ok=True)
        dest = download_dir / f"download-{_uuid.uuid4().hex}.zip"
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "umni-ecosystem-backend"})
            with urllib.request.urlopen(request, timeout=30) as response, open(dest, "wb") as output:
                shutil.copyfileobj(response, output)
            self.install_from_zip(dest, source="url", source_url=url)
            return True
        except Exception as e:
            Logger.err(f"Download install failed: {e}", LoggerType.PLUGINS)
            return False
        finally:
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
