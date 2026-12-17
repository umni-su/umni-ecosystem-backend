from datetime import datetime
from typing import Any, Dict, Optional


def serialize_sensor(sensor: Any, include_device: bool = False) -> Dict[str, Any]:
    last_sync = getattr(sensor, "last_sync", None)
    if isinstance(last_sync, datetime):
        last_sync = last_sync.isoformat()
    sensor_type = getattr(sensor, "type", None)
    if hasattr(sensor_type, "value"):
        sensor_type = sensor_type.value
    data = {
        "id": getattr(sensor, "id", None),
        "device_id": getattr(sensor, "device_id", None),
        "type": sensor_type,
        "capability": getattr(sensor, "capability", None),
        "identifier": getattr(sensor, "identifier", None),
        "active": getattr(sensor, "active", True),
        "role": getattr(sensor, "role", None),
        "name": getattr(sensor, "name", None),
        "visible_name": getattr(sensor, "visible_name", None),
        "options": getattr(sensor, "options", None),
        "value": getattr(sensor, "value", None),
        "unit": getattr(sensor, "unit", None),
        "icon": getattr(sensor, "icon", None),
        "last_sync": last_sync,
    }
    if include_device:
        device = getattr(sensor, "device", None)
        if device is not None:
            data["device"] = serialize_device(device, include_sensors=False)
    return data


def serialize_device(device: Any, include_sensors: bool = True) -> Optional[Dict[str, Any]]:
    if device is None:
        return None
    data = {
        "id": getattr(device, "id", None),
        "name": getattr(device, "name", None),
        "title": getattr(device, "title", None),
        "external_id": getattr(device, "external_id", None),
        "type": getattr(device, "type", None),
        "online": getattr(device, "online", None),
        "plugin_id": getattr(device, "plugin_id", None),
        "capabilities": getattr(device, "capabilities", None),
        "meta": getattr(device, "meta", None),
    }
    if include_sensors:
        sensors = getattr(device, "sensors", None) or []
        data["sensors"] = [serialize_sensor(sensor) for sensor in sensors]
    return data
