import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, Any, Optional, List

from pydantic import Field
from zeroconf import Zeroconf

from classes.l10n.l10n import _
from classes.devices.device_registry import device_registry
from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from models.device_model_relations import DeviceModelWithRelations
from models.device_netif import DeviceNetifBase
from models.device_scan_model import DeviceScanModelNetwork, DeviceScanModel
from models.log_model import LogEntityCode
from models.enums.log_code import LogCode
from models.plugin_model import PluginModel
from models.sensor_model import SensorModelWithDevice
from plugins.base_plugin import BasePlugin, BasePluginConfig
from plugins.core.umni_devices.classes.device_auth import (
    get_token, make_client, encrypt_token, update_umni_meta,
    AUTH_NONE, AUTH_OK, AUTH_OFFLINE, AUTH_REQUIRED, TOKEN_FIELD
)
from plugins.core.umni_devices.classes.device_rest_commands import (
    DeviceRestCommands, Capability, SettingCapability, PortOptionBase, HTTPError
)
from plugins.core.umni_devices.classes.device_synchronizer import DeviceSynchronizer
from plugins.core.umni_devices.classes.mds_scanner import MDNSScanner
from plugins.core.umni_devices.classes.syslog_listener import SyslogListener, SyslogMessage
from plugins.core.umni_devices.models.mdns_models import MDNSScanResult, MDNSDevice
from repositories.device_repository import DeviceRepository


class UmniDevicesConfig(BasePluginConfig):
    """Конфигурация плагина UMNI Devices"""
    service_type: str = "_umni_api._tcp.local."
    health_check_interval: int = 30  # Интервал проверки статуса (сек)
    offline_timeout: int = 300  # Через сколько секунд считать устройство оффлайн
    syslog_addr: str = "0.0.0.0"
    syslog_port: int = 514
    allow_bearer_fallback: bool = False  # Повторять запрос с Bearer, если HMAC отклонён (токен уходит открытым текстом)
    opentherm_poll_interval: int = Field(default=300, ge=10)  # Опрос OpenTherm по REST (сек)

    def __init__(self, **data):
        super().__init__(**data)
        self.model_fields['service_type'].description = _('Service type')
        self.model_fields['health_check_interval'].description = _('Health check interval')
        self.model_fields['offline_timeout'].description = _('Offline timeout (seconds)')
        self.model_fields['syslog_port'].description = _('Syslog port')
        self.model_fields['syslog_addr'].description = _('Syslog address')
        self.model_fields['allow_bearer_fallback'].description = _(
            'Allow Bearer fallback when HMAC is rejected (token is sent in plain text)')
        self.model_fields['opentherm_poll_interval'].description = _(
            'OpenTherm poll interval (seconds)')


class UmniDevicesPlugin(BasePlugin):
    """Плагин для мониторинга устройств UMNI (mDNS, HMAC-авторизация)"""

    config_class = UmniDevicesConfig
    plugin_name = "umni_devices"
    syslog: SyslogListener

    def __init__(self, plugin_model: 'PluginModel'):
        super().__init__(plugin_model)
        self.chunk_size = 20
        self._stop_event = threading.Event()
        self._health_thread = None
        self._executor = ThreadPoolExecutor(max_workers=20)

        # Кэш для отслеживания последней синхронизации
        self._last_sync_cache: Dict[int, datetime] = {}
        self._sync_interval = 300  # 5 минут
        # external_id -> (рабочий IP, время проверки)
        self._ip_cache: Dict[str, tuple] = {}
        # device_id -> время последнего REST-опроса OpenTherm
        self._opentherm_poll_cache: Dict[int, float] = {}

        self.zeroconf = Zeroconf()
        self.scanner = MDNSScanner(self.config.service_type)
        self.scanner.start(self.zeroconf)

    def run_syslog(self):
        self.syslog = SyslogListener(
            host=self.config.syslog_addr,
            port=self.config.syslog_port,
            token_resolver=self._token_for,
        )

        def new_syslog_message(msg: SyslogMessage):
            device = self.get_device(msg.device_name)
            if device is None:
                Logger.debug(f"Syslog from unknown device: {msg.device_name}", LoggerType.PLUGINS)
                return
            identifier = msg.data.identifier
            if msg.data.capability == SettingCapability.OPENTHERM.value:
                # Прошивка публикует enable-состояния с subtype ch/dhw,
                # а сенсоры называются ch_en/dhw_en.
                identifier = {'ch': 'ch_en', 'dhw': 'dhw_en'}.get(identifier, identifier)
            value = round(msg.data.value, 2) if isinstance(msg.data.value, float) else msg.data.value
            self.manager.update_value_in_db(
                device_name=device.unique_id,
                sensor_identifier=identifier,
                value=value
            )

            # Logger.debug(f"SYSLOG [{msg.timestamp.strftime('%H:%M:%S')}] "
            #              f"{msg.source_host}:{msg.source_port} "
            #              f"{msg.device_name} [{msg.topic}] "
            #              f"data: {msg.data}", LoggerType.PLUGINS)

        self.syslog.add_handler(new_syslog_message)
        self.syslog.start()

    def execute(self, data: Dict[str, Any] = None) -> Any:
        """Фоновая задача - обновление статуса устройств"""

        self._sync_devices_from_db()

        self.scanner.update_status()

        self._start_health_check()

        self.run_syslog()

        return {
            "status": "running",
            "total_devices": len(self.scanner.get_devices()),
            "online": len(self.scanner.get_online_devices()),
            "offline": len(self.scanner.get_offline_devices())
        }

    def on_stop(self):
        """Остановка плагина"""
        self._stop_health_check()
        if hasattr(self, '_executor'):
            self._executor.shutdown(wait=False, cancel_futures=True)
        self.scanner.stop()
        self.zeroconf.close()
        self.syslog.stop()
        Logger.debug(f"Plugin {self.name} stopped")
        super().on_stop()

    def on_config_update(self, new_config: Dict[str, Any]):
        """Обновление конфигурации"""
        super().on_config_update(new_config)

        # Обновляем service_type если изменился
        if self.is_running:
            self.scanner.service_type = self.config.service_type

    def scan_devices(self) -> List[DeviceScanModel]:
        """
        Сканирование устройств через mDNS.
        Вызывается из API.
        """
        devices = []

        for mdns_device in self.scanner.get_devices():
            # Проверяем доступность
            if not self._check_port(
                    ip=mdns_device.ip,
                    port=mdns_device.port
            ):
                continue

            # Получаем системную информацию (с токеном, если устройство уже привязано)
            token = self._token_for(mdns_device.unique_id)
            controller = self._client(mdns_device, token)
            sys_info = None
            try:
                sys_info = controller.get_system_info()
            except HTTPError:
                sys_info = None

            # Формируем модель устройства
            device = DeviceScanModel(
                plugin_id=self.db_id,
                external_id=mdns_device.unique_id,
                name=mdns_device.name,
                type=self.name,
                ip=mdns_device.ip,
                port=mdns_device.port,
                title=mdns_device.title,
                auth_state=self._auth_state_from(sys_info, token),
                extra={
                    'service_name': mdns_device.service_name,
                    'server': mdns_device.server
                }
            )

            # Добавляем capabilities если есть
            if sys_info is not None and sys_info.success and sys_info.data:
                device.capabilities = list(sys_info.data.capabilities)

                # Добавляем сетевую информацию
                device.networks = []
                for net in sys_info.data.networks:
                    device.networks.append(
                        DeviceScanModelNetwork(
                            device_id=mdns_device.unique_id,
                            name=net.name,
                            mac=net.mac,
                            ip=net.ip,
                            mask=net.mask,
                            gw=net.gw
                        )
                    )

            devices.append(device)
            Logger.info(f"Scanned device: {mdns_device.name} ({mdns_device.ip})")

        return devices

    def get_plugin_devices(self) -> List[DeviceModelWithRelations]:
        return DeviceRepository.get_device_by_plugin_id(
            plugin_id=self.db_id
        )

    def set_sensor_value(
            self,
            sensor: SensorModelWithDevice,
            value: Any
    ) -> bool:
        """Установка значения сенсора"""
        mdns_device = self.get_device(sensor.device.external_id)
        try:
            controller = self._client(mdns_device)
            # OUTPUTS
            if sensor.capability == Capability.OUTPUTS.value:
                port_options = PortOptionBase.model_validate(sensor.options)
                controller.switch_output(
                    index=port_options.index,
                    level=bool(value)
                )
            # OPENCOLLECTORS
            elif sensor.capability == Capability.OPENCOLLECTORS.value:
                port_options = PortOptionBase.model_validate(sensor.options)
                controller.switch_opencollectors(
                    index=port_options.index,
                    level=bool(value)
                )
            # OPENTHERM
            elif sensor.capability == Capability.OPENTHERM.value:
                return self._set_opentherm_value(controller, sensor, value)
            Logger.debug(f"Set sensor: {sensor.device.external_id}, {sensor.capability}, {value}")
        except Exception as e:
            Logger.err(str(e), LoggerType.PLUGINS)
            return False
        return True

    @staticmethod
    def _opentherm_value(sensor: SensorModelWithDevice, value: Any):
        """Привести значение к bool/int, как его ждёт прошивка."""
        if sensor.type is DeviceSensorTypeEnum.SETPOINT:
            options = sensor.options or {}
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            number = min(max(number, options.get('min', 0)), options.get('max', 100))
            return int(round(number))
        return value is True or str(value).strip().lower() in ('1', 'true', 'on', 'yes')

    def _set_opentherm_value(
            self,
            controller: DeviceRestCommands,
            sensor: SensorModelWithDevice,
            value: Any,
    ) -> bool:
        key = sensor.identifier
        if not key:
            return False
        # Сброс ошибки: свитч отражает reset_available, запись шлёт команду reset.
        # Срабатываем на любое переключение — иначе «выключение» уже включённого
        # свитча не отправило бы команду.
        if key == 'reset':
            response = controller.reset_opentherm_fault()
            return bool(response.success and response.data and response.data.reset_sent)

        converted = self._opentherm_value(sensor, value)
        if converted is None:
            Logger.err(f"Invalid OpenTherm value for {key}: {value!r}", LoggerType.PLUGINS)
            return False

        response = controller.configure_opentherm(**{key: converted})
        if response.success:
            device_registry.update_sensor_value(sensor.id, converted)
        return bool(response.success)

    def locate(
            self,
            external_id: str,
    ) -> bool:
        mdns_device = self.get_device(external_id)
        if isinstance(mdns_device, MDNSDevice):
            controller = self._client(mdns_device)
            res = controller.beep(5, 100, 140)
            return res.success
        return False

    # ========== Внутренние методы ==========

    def _candidate_ips(self, external_id: str, preferred: Optional[str] = None,
                       device: Optional[DeviceModelWithRelations] = None,
                       extra: Optional[List[str]] = None) -> List[str]:
        """Все известные адреса устройства: из запроса, mDNS, registry и БД."""
        ips: List[str] = []

        def add(value: Optional[str]):
            if value and value != '0.0.0.0' and ':' not in value and value not in ips:
                ips.append(value)

        add(preferred)
        for value in (extra or []):
            add(value)
        mdns_device = self.get_device(external_id)
        if mdns_device:
            for value in (mdns_device.ips or [mdns_device.ip]):
                add(value)
        if device is None:
            device = DeviceRepository.get_device_by_external_id(external_id)
        if device:
            for value in self.manager.registry.get_device_ips(device.id):
                add(value)
            # wifi_ap (адрес точки доступа устройства) пробуем последним
            interfaces = sorted(
                device.network_interfaces or [],
                key=lambda ni: getattr(ni, 'name', '') == 'wifi_ap'
            )
            for ni in interfaces:
                add(ni.ip)
        return ips

    def _token_for(self, external_id: str) -> Optional[str]:
        """Токен привязанного устройства (расшифрованный) или None"""
        device = DeviceRepository.get_device_by_external_id(external_id)
        if device is None:
            return None
        return get_token(device.meta)

    def _resolve_ip(self, external_id: str, preferred: Optional[str] = None,
                    port: int = 80) -> Optional[str]:
        """Рабочий адрес устройства с кэшем на минуту (у eth+wifi их несколько)."""
        cached = self._ip_cache.get(external_id)
        if cached and time.time() - cached[1] < 60:
            return cached[0]

        candidates = self._candidate_ips(external_id, preferred)
        for ip in candidates:
            if self._check_port(ip, port):
                self._ip_cache[external_id] = (ip, time.time())
                mdns_device = self.get_device(external_id)
                if mdns_device and ip not in (mdns_device.ips or []):
                    mdns_device.ips = (mdns_device.ips or []) + [ip]
                return ip

        return preferred or (candidates[0] if candidates else None)

    def _client(self, mdns_device: MDNSDevice, token: Optional[str] = None) -> DeviceRestCommands:
        ip = self._resolve_ip(mdns_device.unique_id, port=mdns_device.port) or mdns_device.ip
        if token is None:
            token = self._token_for(mdns_device.unique_id)
        return make_client(
            ip=ip,
            token=token,
            allow_bearer_fallback=self.config.allow_bearer_fallback,
        )

    @staticmethod
    def _auth_state_from(sys_info, token: Optional[str]) -> str:
        if sys_info is None or not sys_info.success:
            return AUTH_REQUIRED
        return AUTH_OK if token else AUTH_NONE

    def bind_token(self, external_id: str, token: str, ip: Optional[str] = None,
                   ips: Optional[List[str]] = None) -> Dict[str, Any]:
        """
        Привязать токен устройства: проверить HMAC-запросом systeminfo и сохранить зашифрованным.
        Если устройства ещё нет в БД — зарегистрировать его.
        Адрес пробуется по всем кандидатам: у eth+wifi устройств их несколько.
        Возвращает {"state": ok|required|offline|mismatch, "created": bool, "device_id": int|None,
        "tried": [...]}.
        """
        def result(state: str, created: bool = False, device_id: Optional[int] = None,
                   tried: Optional[List[str]] = None) -> Dict[str, Any]:
            return {"state": state, "created": created, "device_id": device_id, "tried": tried or []}

        device = DeviceRepository.get_device_by_external_id(external_id)
        mdns_device = self.get_device(external_id)
        candidates = self._candidate_ips(external_id, ip, device, extra=ips)
        if not candidates:
            return result(AUTH_OFFLINE)

        res = None
        working_ip = None
        for candidate in candidates:
            client = make_client(ip=candidate, token=token, timeout=3,
                                 allow_bearer_fallback=self.config.allow_bearer_fallback)
            try:
                response = client.get_system_info()
            except HTTPError as e:
                if e.status_code == 401:
                    # Адрес достижим, но токен не подошёл — дальше пробовать смысла нет
                    return result(AUTH_REQUIRED, tried=candidates)
                continue
            except Exception as e:
                Logger.debug(f"Token check via {candidate} failed: {e}", LoggerType.PLUGINS)
                continue
            if response.success and response.data is not None:
                res = response
                working_ip = candidate
                break

        if res is None or working_ip is None:
            Logger.err(
                f"Token check failed for {external_id}: no reachable address in {candidates}",
                LoggerType.PLUGINS)
            return result(AUTH_OFFLINE, tried=candidates)

        ip = working_ip
        self._ip_cache[external_id] = (ip, time.time())
        if mdns_device:
            mdns_device.ip = ip
            if ip not in (mdns_device.ips or []):
                mdns_device.ips = (mdns_device.ips or []) + [ip]
        # unknown-хосты не привязываем: external_id должен быть однозначным
        if res.data.hostname != external_id:
            Logger.warn(
                f"Token bind rejected: device hostname '{res.data.hostname}' != '{external_id}'",
                LoggerType.PLUGINS)
            return result('mismatch')

        created = False
        if device is None:
            device = device_registry.register_device(
                plugin_id=self.db_id,
                external_id=external_id,
                name=external_id,
                device_type=self.name,
                capabilities=list(res.data.capabilities),
                free_heap=res.data.heap.free,
                total_heap=res.data.heap.total,
                title=(mdns_device.title if mdns_device else None) or res.data.title,
                fw_ver=res.data.fw_ver,
            )
            if device is None:
                Logger.err(f"Token bind failed: cannot register device {external_id}", LoggerType.PLUGINS)
                return result(AUTH_OFFLINE)
            created = True
            device_registry.ip_store.set_ip(device.id, ip)
            for net in res.data.networks:
                DeviceRepository.save_network_interface(DeviceNetifBase(
                    device_id=device.id,
                    name=net.name,
                    mac=net.mac,
                    ip=net.ip,
                    mask=net.mask,
                    gw=net.gw,
                    last_sync=datetime.now()
                ))
        else:
            device_registry.ip_store.set_ip(device.id, ip)

        meta = update_umni_meta(
            device.meta,
            auth=AUTH_OK,
            auth_mode=client.last_auth_mode,
            **{TOKEN_FIELD: encrypt_token(token)}
        )
        DeviceRepository.update_device_meta(device.id, meta)

        Logger.info(
            f"UMNI device {external_id} token {'registered' if created else 'updated'} "
            f"(auth_mode={client.last_auth_mode})",
            LoggerType.PLUGINS,
            with_db=True,
            entity_code=LogEntityCode(id=device.id, code=LogCode.DEVICE_REGISTERED) if created else None
        )
        return result(AUTH_OK, created=created, device_id=device.id)

    def _sync_devices_from_db(self):
        """Синхронизирует устройства из БД с mDNS сканером"""
        try:
            # Получаем все устройства этого плагина из БД
            devices = self.repository.get_device_by_plugin_id(self.db_id)

            if not devices:
                Logger.debug("No devices in DB to sync")
                return

            Logger.debug(f"Syncing {len(devices)} devices from database")

            for device in devices:
                # Проверяем, есть ли уже такое устройство в сканере
                existing = self.scanner.get_device_by_unique_id(
                    unique_id=device.external_id
                )

                if not existing:
                    ips = self._candidate_ips(device.external_id, device=device)
                    mdns_device = MDNSDevice(
                        unique_id=device.external_id,
                        name=device.name,
                        ip=ips[0] if ips else "0.0.0.0",
                        ips=ips,
                        port=80,  # default port
                        service_type=self.config.service_type,
                        properties={},
                        service_name=device.external_id,
                        server=device.external_id,
                        last_seen=device.last_sync
                    )

                    # Добавляем в сканер
                    self.scanner.scan_result.add_device(mdns_device)
                    Logger.debug(f"Restored device from DB: {device.name} ({device.external_id})")

        except Exception as e:
            Logger.err(f"Error syncing devices from DB: {e}")

    def _start_health_check(self):
        """Запускает периодическую проверку статуса"""
        if self._health_thread and self._health_thread.is_alive():
            return
        if self._stop_event:
            self._stop_event.clear()
        self._health_thread = threading.Thread(
            target=self._health_check_worker,
            daemon=True,
            name=f"HealthCheck-{self.name}"
        )
        self._health_thread.start()
        Logger.debug(f"Health check started (interval: {self.config.health_check_interval}s)")

    def _stop_health_check(self):
        """Останавливает проверку статуса"""
        if not self._health_thread or not self._health_thread.is_alive():
            return

        if self._stop_event:
            self._stop_event.set()

        self._health_thread.join(timeout=5)
        Logger.debug("Health check stopped")

    def _health_check_worker(self):
        """Рабочий поток для проверки статуса устройств"""
        while not self._stop_event.is_set():
            try:
                # Проверяем, не завершается ли интерпретатор
                if self._executor._shutdown:
                    Logger.debug("Executor shut down, exiting health check")
                    break

                # Восстанавливаем в сканер устройства, зарегистрированные через
                # REST после старта плагина (раньше это делалось только в execute()).
                self._sync_devices_from_db()

                devices = self.get_plugin_devices()
                self._check_devices_parallel(devices)

                # Используем wait с таймаутом
                self._stop_event.wait(self.config.health_check_interval)

            except RuntimeError as e:
                if "interpreter shutdown" in str(e) or "cannot schedule new futures" in str(e):
                    Logger.debug("Interpreter shutdown detected, exiting")
                    break
                Logger.err(f"Error in health check: {e}", LoggerType.PLUGINS)
                time.sleep(self.config.health_check_interval)
            except Exception as e:
                Logger.err(f"Error in health check: {e}", LoggerType.PLUGINS)
                time.sleep(self.config.health_check_interval)

        Logger.debug("Health check worker stopped")

    def _check_devices_parallel(self, devices: List[DeviceModelWithRelations]):
        """Параллельная проверка устройств"""
        # Проверяем, что executor еще работает
        if not self._executor or self._executor._shutdown:
            Logger.debug("Executor is shut down, skipping check")
            return

        chunk_size = self.chunk_size
        chunks = [devices[i:i + chunk_size] for i in range(0, len(devices), chunk_size)]

        for chunk in chunks:
            # Проверяем stop_event
            if self._stop_event.is_set():
                Logger.debug("Stop event set, canceling checks")
                return

            futures = []
            for device in chunk:
                if self._stop_event.is_set():
                    break
                try:
                    future = self._executor.submit(self._check_single_device, device)
                    futures.append(future)
                except RuntimeError as e:
                    if "cannot schedule new futures" in str(e):
                        Logger.debug("Cannot submit task (interpreter shutting down)")
                        return
                    raise

            for future in futures:
                if self._stop_event.is_set():
                    break
                try:
                    future.result(timeout=10)
                except Exception as e:
                    Logger.debug(f"Device check error: {e}")

    def _check_single_device(self, device: DeviceModelWithRelations):
        mdns_device = self.scanner.get_device_by_unique_id(device.external_id)
        # TODO make retries
        if not mdns_device:
            if device.online:
                self.manager.registry.set_offline(device.external_id)
                Logger.err(
                    f'[ID{device.id}, {device.external_id}] Failed to check (not found in mdns scanner repository)',
                    LoggerType.PLUGINS)
            return

        port = mdns_device.port or 80
        ip = self._resolve_ip(device.external_id, port=port) or mdns_device.ip
        if not self._check_port(ip=ip, port=port):
            # адрес мог устареть: сбрасываем кэш и пробуем остальные интерфейсы
            self._ip_cache.pop(device.external_id, None)
            ip = self._resolve_ip(device.external_id, port=port) or ip
        if not self._check_port(ip=ip, port=port):
            if device.online:
                self.manager.registry.set_offline(device.external_id)
                Logger.err(f'[ID{device.id}, {device.external_id}] Failed to check (telnet error)', LoggerType.PLUGINS)
            return
        mdns_device.ip = ip

        Logger.debug(f'[ID{device.id}, {device.external_id}] Successfully checked by telnet', LoggerType.PLUGINS)
        # TODO event_bus.publish(EventType.DEVICE_PING_OK, device=device)

        # TODO other checks

        last_ot_poll = self._opentherm_poll_cache.get(device.id)
        poll_interval = max(1, int(self.config.opentherm_poll_interval))
        poll_opentherm = last_ot_poll is None or time.time() - last_ot_poll >= poll_interval

        saver = DeviceSynchronizer(
            mdns_info=mdns_device,
            device=device,
            allow_bearer_fallback=self.config.allow_bearer_fallback,
            device_type=self.name,
            poll_opentherm=poll_opentherm,
        )

        saver.sync_device()
        if saver.opentherm_attempted:
            self._opentherm_poll_cache[device.id] = time.time()

    def _check_port(self, ip: str, port: int, timeout: float = 1.5) -> bool:
        """Быстрая проверка порта (telnet)"""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            result = sock.connect_ex((ip, port))
            sock.close()
            return result == 0
        except:
            return False

    # ========== Колбэки ==========

    def _on_device_added(self, device: MDNSDevice):
        """Новое устройство обнаружено"""
        Logger.info(f"Device ONLINE: {device.name} ({device.unique_id}) -> {device.ip}:{device.port}")
        controller = DeviceRestCommands(
            ip_address=device.ip
        )
        try:
            _system_info = controller.get_system_info()
            if _system_info.success is True:
                self.manager.registry.register_device(
                    plugin_id=self.db_id,
                    name=_system_info.data.hostname,
                    external_id=_system_info.data.hostname,
                    capabilities=_system_info.data.capabilities,
                    free_heap=_system_info.data.heap.free,
                    total_heap=_system_info.data.heap.total
                )
        except Exception as e:
            Logger.err(str(e), LoggerType.PLUGINS)

    def _on_device_removed(self, unique_id: str):
        """Устройство удалено из mDNS"""
        Logger.info(f"Device REMOVED: {unique_id}")

    def _on_device_updated(self, old_device: MDNSDevice, new_device: MDNSDevice):
        """Данные устройства обновлены"""
        if old_device.ip != new_device.ip:
            Logger.info(f"Device IP changed: {old_device.name} ({old_device.ip} -> {new_device.ip})")
        else:
            Logger.debug(f"Device updated: {new_device.name}")

    def _on_device_status_change(self, device: MDNSDevice, is_online: bool):
        """Общий обработчик изменения статуса"""
        if is_online:
            self.manager.registry.set_online(device.unique_id)
        else:
            self.manager.registry.set_offline(device.unique_id)

    def _on_device_offline(self, device: MDNSDevice):
        """Устройство стало оффлайн (не отвечает)"""
        self._on_device_status_change(device, False)
        Logger.warn(f"Device OFFLINE: {device.name} ({device.unique_id}) - last seen: {device.last_seen}")

    def _on_device_online(self, device: MDNSDevice):
        """Устройство стало оффлайн (не отвечает)"""
        self._on_device_status_change(device, True)
        Logger.debug(f"Device ONLINE: {device.name} ({device.unique_id}) - last seen: {device.last_seen}")

    # ========== Публичные методы ==========

    def get_devices(self) -> List[MDNSDevice]:
        """Все устройства"""
        return self.scanner.get_devices()

    def get_online_devices(self) -> List[MDNSDevice]:
        """Онлайн устройства"""
        return self.scanner.get_online_devices()

    def get_offline_devices(self) -> List[MDNSDevice]:
        """Оффлайн устройства"""
        return self.scanner.get_offline_devices()

    def get_device(self, unique_id: str) -> Optional[MDNSDevice]:
        """Устройство по ID"""
        return self.scanner.get_device_by_unique_id(unique_id)

    def get_devices_by_ip(self, ip: str) -> List[MDNSDevice]:
        """Устройства по IP"""
        return self.scanner.get_devices_by_ip(ip)

    def force_refresh(self) -> MDNSScanResult:
        """Принудительное обновление статуса"""
        return self.scanner.update_status()
