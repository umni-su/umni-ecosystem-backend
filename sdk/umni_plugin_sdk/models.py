from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict

from .sensor_types import DeviceSensorTypeEnum


class DeviceDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: Optional[int] = None
    name: Optional[str] = None
    title: Optional[str] = None
    external_id: Optional[str] = None
    type: Optional[str] = None
    online: Optional[bool] = None
    plugin_id: Optional[int] = None
    capabilities: Optional[List[str]] = None
    meta: Optional[Dict[str, Any]] = None
    sensors: List["SensorDTO"] = []


class SensorDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: Optional[int] = None
    device_id: Optional[int] = None
    type: Optional[DeviceSensorTypeEnum] = None
    capability: Optional[str] = None
    identifier: Optional[str] = None
    active: Optional[bool] = True
    role: Optional[str] = None
    name: Optional[str] = None
    visible_name: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    value: Any = None
    unit: Optional[str] = None
    icon: Optional[str] = None
    last_sync: Optional[datetime] = None
    device: Optional[DeviceDTO] = None

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(mode="json")


class NetworkDTO(BaseModel):
    device_id: Optional[str] = None
    name: Optional[str] = None
    mac: Optional[str] = None
    ip: Optional[str] = None
    mask: Optional[str] = None
    gw: Optional[str] = None


class DeviceScanDTO(BaseModel):
    external_id: str
    name: str
    type: Optional[str] = None
    capabilities: Optional[List[str]] = None
    networks: Optional[List[NetworkDTO]] = None
    ip: Optional[str] = None
    port: Optional[int] = None
    extra: Optional[Dict[str, Any]] = None
    title: Optional[str] = None
    auth_state: Optional[str] = None


DeviceDTO.model_rebuild()
