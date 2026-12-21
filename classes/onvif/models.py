#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  #
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Literal, Optional

from pydantic import BaseModel, Field


class OnvifProbeRequest(BaseModel):
    ip: str
    port: int = Field(default=80, ge=1, le=65535)
    username: Optional[str] = None
    password: Optional[str] = None


class OnvifSyncRequest(BaseModel):
    ip: Optional[str] = None
    port: Optional[int] = Field(default=None, ge=1, le=65535)


class OnvifDeviceInfoModel(BaseModel):
    manufacturer: str = ''
    model: str = ''
    firmware: str = ''
    serial: str = ''
    hardware_id: str = ''


class OnvifProfileModel(BaseModel):
    token: str
    name: str
    encoding: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    # Полная нормализованная ссылка (без кредов) — диагностика и fallback
    rtsp_uri: str
    # Путь относительно ip:port камеры (как primary/secondary в форме камеры)
    rtsp_path: str = ''
    rtsp_port: int = 554
    ptz: bool = False


class OnvifProbeResponse(BaseModel):
    device: OnvifDeviceInfoModel
    profiles: list[OnvifProfileModel] = []
    ptz_supported: bool = False
    ptz_profile_token: Optional[str] = None


class OnvifDiscoveredDeviceModel(BaseModel):
    ip: str
    port: int
    manufacturer: str = ''
    model: str = ''
    firmware: str = ''
    serial: str = ''
    requires_auth: bool = False


class OnvifDiscoverResponse(BaseModel):
    devices: list[OnvifDiscoveredDeviceModel] = []
    scanned_subnets: list[str] = []
    duration_ms: int = 0


class OnvifPresetModel(BaseModel):
    token: str
    name: str


class OnvifPtzInfoResponse(BaseModel):
    supported: bool = False
    zoom_supported: bool = False
    presets: list[OnvifPresetModel] = []


class OnvifPtzMoveRequest(BaseModel):
    direction: Literal['up', 'down', 'left', 'right', 'zoom_in', 'zoom_out']
    speed: float = Field(default=0.25, ge=0.05, le=1.0)
    duration_ms: int = Field(default=400, ge=100, le=2000)


class OnvifPtzGotoRequest(BaseModel):
    token: str
