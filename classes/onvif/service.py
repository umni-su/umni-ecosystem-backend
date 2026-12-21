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

import threading
import time
from typing import Optional, TYPE_CHECKING
from urllib.parse import urlsplit

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.onvif.client import OnvifClient, OnvifError, OnvifUnsupportedError, PtzTarget
from classes.onvif.models import (
    OnvifDeviceInfoModel,
    OnvifImagingInfoResponse,
    OnvifImagingOptionsModel,
    OnvifImagingSettingsModel,
    OnvifImagingUpdateRequest,
    OnvifOsdInfoResponse,
    OnvifOsdItemModel,
    OnvifOsdOptionsModel,
    OnvifOsdSaveRequest,
    OnvifPresetModel,
    OnvifProbeResponse,
    OnvifProfileModel,
    OnvifPtzInfoResponse,
    OnvifPtzMoveRequest,
)
from config.dependencies import get_ecosystem

if TYPE_CHECKING:
    from models.camera_model import CameraModelWithRelations


def parse_rtsp_uri(uri: str, host: str) -> dict:
    """Разбирает RTSP URI устройства на поля формы камеры.

    Хост из ответа камеры игнорируется (подставляется адрес из формы),
    вшитые логин/пароль отбрасываются: креды не сохраняем в primary/secondary,
    авторизацию добавит CameraStream.prepare_link из зашифрованных полей.
    """
    parts = urlsplit(uri.strip())
    if not parts.scheme or not parts.hostname:
        raise OnvifError('Device returned invalid RTSP URI')
    scheme = parts.scheme.lower()
    port = parts.port or (554 if scheme == 'rtsp' else 0)
    netloc = f'{host}:{port}' if port else host
    query = f'?{parts.query}' if parts.query else ''
    return {
        'uri': f'{scheme}://{netloc}{parts.path}{query}',
        'path': f'{parts.path.lstrip("/")}{query}',
        'port': port,
        'scheme': scheme,
    }


def normalize_rtsp_uri(uri: str, host: str) -> str:
    """Полная RTSP-ссылка без кредов (совместимость)."""
    return parse_rtsp_uri(uri, host)['uri']


class OnvifService:
    # Разрешённая PTZ-цель (XAddr, namespace, profile token) кэшируется,
    # чтобы каждое нажатие кнопки не делало GetServices/GetCapabilities/GetProfiles.
    _ptz_cache: dict[int, tuple[str, float, PtzTarget]] = {}
    _ptz_cache_lock = threading.Lock()
    _ptz_cache_ttl = 600.0

    @classmethod
    def _decrypt_password(cls, encrypted: Optional[str]) -> Optional[str]:
        if not encrypted:
            return None
        return get_ecosystem().crypto.decrypt(encrypted)

    @classmethod
    def _client(
            cls,
            ip: str,
            port: int = 80,
            username: Optional[str] = None,
            password: Optional[str] = None,
    ) -> OnvifClient:
        if not ip:
            raise OnvifError('Camera IP address is not set')
        return OnvifClient(ip=ip, port=port or 80, username=username, password=password)

    @classmethod
    def _camera_client(cls, camera: "CameraModelWithRelations") -> OnvifClient:
        return cls._client(
            ip=camera.ip,
            port=camera.onvif_port or 80,
            username=camera.username,
            password=cls._decrypt_password(camera.password),
        )

    @classmethod
    def probe(
            cls,
            ip: str,
            port: int = 80,
            username: Optional[str] = None,
            password: Optional[str] = None,
    ) -> OnvifProbeResponse:
        client = cls._client(ip=ip, port=port, username=username, password=password)
        device = client.get_device_information()
        caps = client.discover()
        ptz_supported = bool(caps.get('ptz') and caps.get('ptz_ns'))

        profiles: list[OnvifProfileModel] = []
        for raw in client.get_profiles():
            parsed = parse_rtsp_uri(client.get_stream_uri(raw['token']), host=ip)
            profiles.append(
                OnvifProfileModel(
                    token=raw['token'],
                    name=raw['name'],
                    encoding=raw.get('encoding'),
                    width=raw.get('width'),
                    height=raw.get('height'),
                    fps=raw.get('fps'),
                    rtsp_uri=parsed['uri'],
                    rtsp_path=parsed['path'],
                    rtsp_port=parsed['port'],
                    ptz=bool(raw.get('ptz_config_token')),
                )
            )

        ptz_profile_token = next((p.token for p in profiles if p.ptz), None)
        if ptz_supported and ptz_profile_token is None and profiles:
            ptz_profile_token = profiles[0].token
        if not ptz_supported:
            ptz_profile_token = None

        return OnvifProbeResponse(
            device=OnvifDeviceInfoModel(**device),
            profiles=profiles,
            ptz_supported=ptz_supported and ptz_profile_token is not None,
            ptz_profile_token=ptz_profile_token,
        )

    @classmethod
    def probe_camera(
            cls,
            camera: "CameraModelWithRelations",
            ip: Optional[str] = None,
            port: Optional[int] = None,
    ) -> OnvifProbeResponse:
        return cls.probe(
            ip=ip or camera.ip,
            port=port or camera.onvif_port or 80,
            username=camera.username,
            password=cls._decrypt_password(camera.password),
        )

    @staticmethod
    def _camera_signature(camera: "CameraModelWithRelations") -> str:
        return f'{camera.ip}|{camera.onvif_port}|{camera.username}'

    @classmethod
    def _invalidate_ptz(cls, camera_id: int) -> None:
        with cls._ptz_cache_lock:
            cls._ptz_cache.pop(camera_id, None)

    @classmethod
    def _ptz_target(
            cls,
            camera: "CameraModelWithRelations",
            refresh: bool = False,
    ) -> PtzTarget:
        signature = cls._camera_signature(camera)
        now = time.monotonic()
        if not refresh:
            with cls._ptz_cache_lock:
                entry = cls._ptz_cache.get(camera.id)
            if entry and entry[0] == signature and entry[1] > now:
                return entry[2]

        client = cls._camera_client(camera)
        target = client.resolve_ptz()
        if target is None:
            raise OnvifUnsupportedError('Camera does not support PTZ')
        with cls._ptz_cache_lock:
            cls._ptz_cache[camera.id] = (signature, now + cls._ptz_cache_ttl, target)
        return target

    @classmethod
    def ptz_info(cls, camera: "CameraModelWithRelations") -> OnvifPtzInfoResponse:
        try:
            target = cls._ptz_target(camera)
        except OnvifUnsupportedError:
            return OnvifPtzInfoResponse(supported=False)
        except OnvifError:
            raise
        presets: list[OnvifPresetModel] = []
        try:
            client = cls._camera_client(camera)
            presets = [
                OnvifPresetModel(token=p['token'], name=p['name'])
                for p in client.get_presets(target)
            ]
        except OnvifError as e:
            Logger.warn(f'[{camera.name}] ONVIF GetPresets failed: {e}', LoggerType.CAMERAS)
        return OnvifPtzInfoResponse(
            supported=True,
            zoom_supported=target.zoom_supported,
            presets=presets,
        )

    @classmethod
    def ptz_move(cls, camera: "CameraModelWithRelations", request: OnvifPtzMoveRequest) -> None:
        x = y = z = 0.0
        speed = request.speed
        if request.direction == 'up':
            y = speed
        elif request.direction == 'down':
            y = -speed
        elif request.direction == 'left':
            x = -speed
        elif request.direction == 'right':
            x = speed
        elif request.direction == 'zoom_in':
            z = speed
        elif request.direction == 'zoom_out':
            z = -speed

        target: Optional[PtzTarget] = None
        client: Optional[OnvifClient] = None
        for attempt in range(2):
            target = cls._ptz_target(camera, refresh=attempt > 0)
            client = cls._camera_client(camera)
            try:
                client.continuous_move(target, x=x, y=y, z=z)
                break
            except OnvifError as e:
                cls._invalidate_ptz(camera.id)
                if attempt:
                    raise
                Logger.warn(f'[{camera.name}] ONVIF PTZ move retry: {e}', LoggerType.CAMERAS)

        try:
            # Ограниченный шаг: камера не продолжит движение, если UI/сеть пропали.
            time.sleep(request.duration_ms / 1000.0)
        finally:
            if target is not None and client is not None:
                client.stop_ptz(target, pan_tilt=bool(x or y), zoom=bool(z))

    @classmethod
    def ptz_goto_preset(cls, camera: "CameraModelWithRelations", token: str) -> None:
        for attempt in range(2):
            target = cls._ptz_target(camera, refresh=attempt > 0)
            client = cls._camera_client(camera)
            try:
                client.goto_preset(target, token)
                return
            except OnvifError as e:
                cls._invalidate_ptz(camera.id)
                if attempt:
                    raise
                Logger.warn(f'[{camera.name}] ONVIF GotoPreset retry: {e}', LoggerType.CAMERAS)

    # ---------- Imaging и OSD ----------

    @staticmethod
    def _build_imaging_response(data: dict) -> OnvifImagingInfoResponse:
        return OnvifImagingInfoResponse(
            supported=True,
            settings=OnvifImagingSettingsModel.model_validate(data.get('settings') or {}),
            options=OnvifImagingOptionsModel.model_validate(data.get('options') or {}),
        )

    @classmethod
    def imaging_info(cls, camera: "CameraModelWithRelations") -> OnvifImagingInfoResponse:
        try:
            data = cls._camera_client(camera).get_imaging_info()
            return cls._build_imaging_response(data)
        except OnvifError as e:
            Logger.warn(f'[{camera.name}] ONVIF imaging unavailable: {e}', LoggerType.CAMERAS)
            return OnvifImagingInfoResponse(supported=False)

    @classmethod
    def imaging_update(
            cls,
            camera: "CameraModelWithRelations",
            request: OnvifImagingUpdateRequest,
    ) -> OnvifImagingInfoResponse:
        patch = request.model_dump(exclude_none=True)
        data = cls._camera_client(camera).update_imaging(patch)
        return cls._build_imaging_response(data)

    @staticmethod
    def _build_osd_response(data: dict) -> OnvifOsdInfoResponse:
        return OnvifOsdInfoResponse(
            supported=True,
            osds=[OnvifOsdItemModel.model_validate(item) for item in data.get('osds') or []],
            options=OnvifOsdOptionsModel.model_validate(data.get('options') or {}),
        )

    @classmethod
    def osd_info(cls, camera: "CameraModelWithRelations") -> OnvifOsdInfoResponse:
        try:
            data = cls._camera_client(camera).get_osd_info()
            return cls._build_osd_response(data)
        except OnvifError as e:
            Logger.warn(f'[{camera.name}] ONVIF OSD unavailable: {e}', LoggerType.CAMERAS)
            return OnvifOsdInfoResponse(supported=False)

    @classmethod
    def osd_save(
            cls,
            camera: "CameraModelWithRelations",
            request: OnvifOsdSaveRequest,
    ) -> OnvifOsdInfoResponse:
        client = cls._camera_client(camera)
        client.save_osd(request.model_dump())
        return cls._build_osd_response(client.get_osd_info())

    @classmethod
    def osd_delete(cls, camera: "CameraModelWithRelations", token: str) -> OnvifOsdInfoResponse:
        client = cls._camera_client(camera)
        client.delete_osd(token)
        return cls._build_osd_response(client.get_osd_info())
