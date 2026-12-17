from datetime import datetime
from typing import Any, Dict, List

from sqlmodel import select

from classes.crypto.crypto import Crypto
from classes.devices.device_registry import device_registry
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from database.session import write_session
from entities.sensor_entity import SensorEntity
from models.device_netif import DeviceNetifBase
from repositories.device_repository import DeviceRepository
from repositories.sensor_repository import SensorRepository
from services.plugins.dto import serialize_device, serialize_sensor


class SdkBridge:
    """Обработка запросов плагина к backend (SDK -> host)."""

    @classmethod
    def handle(cls, plugin_id: int, method: str, params: Dict[str, Any]) -> Any:
        if method == "log":
            cls._log(params)
            return True
        if method == "encrypt":
            return Crypto.encrypt(params.get("value"))
        if method == "decrypt":
            return Crypto.decrypt(params.get("value"))
        if method == "get_device_by_external_id":
            device = DeviceRepository.get_device_by_external_id(params.get("external_id"))
            if device is None or device.plugin_id != plugin_id:
                return None
            return serialize_device(device)
        if method in ("get_plugin_devices", "get_devices"):
            devices = DeviceRepository.get_device_by_plugin_id(plugin_id) or []
            return [serialize_device(device) for device in devices]
        if method == "update_device_meta":
            device = cls._device_for_plugin(plugin_id, params.get("device_id"))
            if device is None:
                return False
            DeviceRepository.update_device_meta(device.id, params.get("meta") or {})
            return True
        if method == "save_network_interface":
            device = cls._device_for_plugin(plugin_id, params.get("device_id"))
            if device is None:
                return False
            DeviceRepository.save_network_interface(
                DeviceNetifBase(
                    device_id=device.id,
                    name=params.get("name") or "wifi",
                    mac=params.get("mac") or device.external_id,
                    ip=params.get("ip"),
                    mask=params.get("mask") or "",
                    gw=params.get("gw") or "",
                    last_sync=datetime.now(),
                )
            )
            return True
        if method in ("set_online", "set_offline"):
            external_id = params.get("external_id")
            device = DeviceRepository.get_device_by_external_id(external_id)
            if device is None or device.plugin_id != plugin_id:
                return False
            if method == "set_online":
                return device_registry.set_online(external_id)
            return device_registry.set_offline(external_id)
        if method == "update_sensor_value":
            sensor = SensorRepository.get_sensor(params.get("sensor_id"))
            if not sensor or not sensor.device:
                return False
            device = DeviceRepository.get_device(sensor.device_id)
            if device is None or device.plugin_id != plugin_id:
                return False
            device_registry.update_sensor_value(sensor.id, params.get("value"))
            return True
        if method == "upsert_sensor":
            return cls._upsert_sensor(plugin_id, params.get("device_id"), params.get("sensor") or {})
        if method == "remove_sensors":
            return cls._remove_sensors(
                plugin_id,
                params.get("device_id"),
                params.get("capabilities") or [],
                params.get("prefixes") or [],
            )
        raise ValueError(f"Unknown SDK method: {method}")

    @classmethod
    def _log(cls, params: Dict[str, Any]) -> None:
        level = (params.get("level") or "info").lower()
        message = str(params.get("message") or "")
        if level == "debug":
            Logger.debug(message, LoggerType.PLUGINS)
        elif level in ("warn", "warning"):
            Logger.warn(message, LoggerType.PLUGINS)
        elif level in ("error", "err"):
            Logger.err(message, LoggerType.PLUGINS)
        else:
            Logger.info(message, LoggerType.PLUGINS)

    @classmethod
    def _device_for_plugin(cls, plugin_id: int, device_id: Any):
        if device_id is None:
            return None
        try:
            device_id = int(device_id)
        except (TypeError, ValueError):
            return None
        device = DeviceRepository.get_device(device_id)
        if device is None or device.plugin_id != plugin_id:
            return None
        return device

    @classmethod
    def _upsert_sensor(cls, plugin_id: int, device_id: Any, data: Dict[str, Any]) -> Any:
        device = cls._device_for_plugin(plugin_id, device_id)
        if device is None:
            return None
        capability = data.get("capability")
        identifier = data.get("identifier") or capability
        if not capability:
            raise ValueError("Sensor capability is required")
        now = datetime.now()
        with write_session() as session:
            sensor = session.exec(
                select(SensorEntity).where(
                    SensorEntity.device_id == device.id,
                    SensorEntity.capability == capability,
                    SensorEntity.identifier == identifier,
                )
            ).first()
            if sensor is None:
                sensor = SensorEntity(
                    device_id=device.id,
                    capability=capability,
                    identifier=identifier,
                    type=data.get("type"),
                    active=data.get("active", True),
                    role=data.get("role"),
                    name=data.get("name") or capability,
                    visible_name=data.get("visible_name") or data.get("name") or capability,
                    options=data.get("options"),
                    unit=data.get("unit"),
                    icon=data.get("icon"),
                    value=data.get("value"),
                    last_sync=now,
                )
                session.add(sensor)
            else:
                for field in (
                    "type",
                    "active",
                    "role",
                    "name",
                    "visible_name",
                    "options",
                    "unit",
                    "icon",
                    "last_sync",
                ):
                    if field in data:
                        setattr(sensor, field, data[field])
                sensor.last_sync = now
                session.add(sensor)
            session.flush()
            return serialize_sensor(sensor)

    @classmethod
    def _remove_sensors(
        cls,
        plugin_id: int,
        device_id: Any,
        capabilities: List[str],
        prefixes: List[str],
    ) -> int:
        device = cls._device_for_plugin(plugin_id, device_id)
        if device is None:
            return 0
        caps = set(capabilities or [])
        pref = tuple(prefixes or [])
        removed = 0
        with write_session() as session:
            sensors = session.exec(
                select(SensorEntity).where(SensorEntity.device_id == device.id)
            ).all()
            for sensor in sensors:
                capability = sensor.capability or ""
                if capability in caps or (pref and capability.startswith(pref)):
                    session.delete(sensor)
                    removed += 1
        return removed
