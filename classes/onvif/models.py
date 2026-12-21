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


class OnvifImagingRangeModel(BaseModel):
    min: float
    max: float


class OnvifImagingSettingsModel(BaseModel):
    brightness: Optional[float] = None
    contrast: Optional[float] = None
    saturation: Optional[float] = None
    sharpness: Optional[float] = None
    backlight_mode: Optional[str] = None
    backlight_level: Optional[float] = None
    exposure_mode: Optional[str] = None
    wide_dynamic_range_mode: Optional[str] = None
    wide_dynamic_range_level: Optional[float] = None
    white_balance_mode: Optional[str] = None
    ir_cut_filter: Optional[str] = None


class OnvifImagingOptionsModel(BaseModel):
    brightness: Optional[OnvifImagingRangeModel] = None
    contrast: Optional[OnvifImagingRangeModel] = None
    saturation: Optional[OnvifImagingRangeModel] = None
    sharpness: Optional[OnvifImagingRangeModel] = None
    backlight_level: Optional[OnvifImagingRangeModel] = None
    wide_dynamic_range_level: Optional[OnvifImagingRangeModel] = None
    backlight_modes: list[str] = []
    exposure_modes: list[str] = []
    wide_dynamic_range_modes: list[str] = []
    white_balance_modes: list[str] = []
    ir_cut_filters: list[str] = []


class OnvifImagingInfoResponse(BaseModel):
    supported: bool = False
    settings: OnvifImagingSettingsModel = Field(default_factory=OnvifImagingSettingsModel)
    options: OnvifImagingOptionsModel = Field(default_factory=OnvifImagingOptionsModel)


class OnvifImagingUpdateRequest(BaseModel):
    brightness: Optional[float] = None
    contrast: Optional[float] = None
    saturation: Optional[float] = None
    sharpness: Optional[float] = None
    backlight_mode: Optional[str] = None
    backlight_level: Optional[float] = None
    exposure_mode: Optional[str] = None
    wide_dynamic_range_mode: Optional[str] = None
    wide_dynamic_range_level: Optional[float] = None
    white_balance_mode: Optional[str] = None
    ir_cut_filter: Optional[str] = None


class OnvifOsdItemModel(BaseModel):
    token: str
    type: str = 'Text'
    text_type: Optional[str] = None
    plain_text: Optional[str] = None
    date_format: Optional[str] = None
    time_format: Optional[str] = None
    position_type: Optional[str] = 'UpperLeft'
    x: Optional[float] = None
    y: Optional[float] = None


class OnvifOsdOptionsModel(BaseModel):
    total: int = 0
    plain_text: int = 0
    date: int = 0
    time: int = 0
    datetime: int = 0
    image: int = 0
    types: list[str] = []
    positions: list[str] = []
    text_types: list[str] = []
    date_formats: list[str] = []
    time_formats: list[str] = []
    font_size_min: Optional[int] = None
    font_size_max: Optional[int] = None


class OnvifOsdInfoResponse(BaseModel):
    supported: bool = False
    osds: list[OnvifOsdItemModel] = []
    options: OnvifOsdOptionsModel = Field(default_factory=OnvifOsdOptionsModel)


class OnvifOsdSaveRequest(BaseModel):
    token: Optional[str] = None
    type: str = 'Text'
    text_type: str = 'Plain'
    plain_text: str = ''
    date_format: Optional[str] = None
    time_format: Optional[str] = None
    position_type: str = 'UpperLeft'
    x: Optional[float] = None
    y: Optional[float] = None


class OnvifOsdDeleteRequest(BaseModel):
    token: str
