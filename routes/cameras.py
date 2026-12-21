#  Copyright (C) 2025 Mikhail Sazanov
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

import os
from typing import Annotated

import cv2
from fastapi import APIRouter, Depends, Query
from starlette.responses import Response

from classes.auth.auth import Auth
from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.onvif import OnvifError, OnvifService
from classes.onvif.discovery import discover_onvif
from classes.onvif.models import (
    OnvifDiscoveredDeviceModel,
    OnvifDiscoverResponse,
    OnvifImagingInfoResponse,
    OnvifImagingUpdateRequest,
    OnvifOsdDeleteRequest,
    OnvifOsdInfoResponse,
    OnvifOsdSaveRequest,
    OnvifProbeRequest,
    OnvifProbeResponse,
    OnvifPtzGotoRequest,
    OnvifPtzInfoResponse,
    OnvifPtzMoveRequest,
    OnvifSyncRequest,
)
from classes.permissions.permission_decorators import register_permission, register_permission_category, \
    register_category_permissions
from classes.permissions.permission_dependency import check_permission, check_any_permission
from classes.storages.camera_storage import CameraStorage
from models.camera_area_model import CameraAreaBaseModel
from models.camera_event_model import CameraEventModel, CameraEventBaseModel
from models.camera_model import CameraBaseModel, CameraModelWithRelations
from models.pagination_model import PaginatedResponse, EventsPageParams, TimelineParams
from repositories.area_repository import CameraAreaRepository
from repositories.camera_events_repository import CameraEventsRepository
from repositories.camera_repository import CameraRepository
from repositories.location_repository import LocationRepository
from repositories.storage_repository import StorageRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut
from starlette.exceptions import HTTPException

from services.cameras.classes.stream_registry import StreamRegistry
from services.cameras.metrics_service import CameraMetricsService
from services.cameras.webrtc.manager import WebRTCManager

tag = "cameras"
cameras = APIRouter(
    prefix='/cameras',
    tags=['cameras']
)

register_category_permissions(
    category_code=tag,
    category_name=_('Cameras management'),
    permissions=[
        {
            "code": f"{tag}:view",
            "name": _("View cameras"),
            "description": _("Allow to view cameras list")
        },
        {
            "code": f"{tag}:create",
            "name": _("Add cameras"),
            "description": _("Allow to create new cameras")
        },
        {
            "code": f"{tag}:update",
            "name": _("Update cameras"),
            "description": _("Allow to update cameras")
        },
        {
            "code": f"{tag}:delete",
            "name": _("Delete cameras"),
            "description": _("Allow to delete cameras")
        }
    ]
)


@cameras.get('', response_model=list[CameraModelWithRelations])
def get_cameras(
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    camera_list = CameraRepository.get_cameras()
    return camera_list


def _validate_stream_storage(storage_id: int):
    storage = StorageRepository.get_storage(storage_id)
    if storage is None:
        raise HTTPException(404, "Storage not found")
    if 'stream' not in (storage.capabilities or []):
        raise HTTPException(400, "Storage does not support streaming")


@cameras.post('', response_model=CameraModelWithRelations)
def add_camera(
        model: CameraBaseModel,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:create"))]
):
    if model.location_id is not None and LocationRepository.get_location(model.location_id) is None:
        raise HTTPException(404, "Location not found")
    _validate_stream_storage(model.storage_id)
    try:
        camera = CameraRepository.add_camera(model)
    except Exception as e:
        Logger.err(f"Failed to add camera: {e}", LoggerType.CAMERAS)
        camera = None
    if camera is None:
        raise HTTPException(status_code=500, detail="Failed to add camera")
    return camera


# Обязательно ДО /{camera_id}: Starlite матчит роуты в порядке регистрации,
# иначе "streams" попадает под path-параметр camera_id (typed int) -> 422.
@cameras.get('/streams')
def get_streams_as_list(
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    return StreamRegistry.get_streams_as_models()


def _get_camera_or_404(camera_id: int) -> CameraModelWithRelations:
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    return camera


@cameras.post('/onvif/discover', response_model=OnvifDiscoverResponse)
def onvif_discover(
        user: Annotated[UserResponseOut, Depends(
            check_any_permission("cameras:create", "cameras:update")
        )]
):
    return discover_onvif()


@cameras.post('/onvif/probe', response_model=OnvifProbeResponse)
def onvif_probe(
        model: OnvifProbeRequest,
        user: Annotated[UserResponseOut, Depends(
            check_any_permission("cameras:create", "cameras:update")
        )]
):
    try:
        return OnvifService.probe(model.ip, model.port, model.username, model.password)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.post('/{camera_id}/onvif/sync', response_model=OnvifProbeResponse)
def onvif_sync(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))],
        model: OnvifSyncRequest | None = None,
):
    camera = _get_camera_or_404(camera_id)
    try:
        return OnvifService.probe_camera(
            camera,
            ip=model.ip if model is not None else None,
            port=model.port if model is not None else None,
        )
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.get('/{camera_id}/onvif/ptz', response_model=OnvifPtzInfoResponse)
def get_camera_ptz(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        return OnvifService.ptz_info(camera)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.post('/{camera_id}/onvif/ptz/move')
def move_camera_ptz(
        camera_id: int,
        model: OnvifPtzMoveRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        OnvifService.ptz_move(camera, model)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return SuccessResponse(success=True)


@cameras.post('/{camera_id}/onvif/ptz/goto')
def goto_camera_preset(
        camera_id: int,
        model: OnvifPtzGotoRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        OnvifService.ptz_goto_preset(camera, model.token)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return SuccessResponse(success=True)


@cameras.get('/{camera_id}/onvif/imaging', response_model=OnvifImagingInfoResponse)
def get_camera_imaging(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    camera = _get_camera_or_404(camera_id)
    return OnvifService.imaging_info(camera)


@cameras.put('/{camera_id}/onvif/imaging', response_model=OnvifImagingInfoResponse)
def update_camera_imaging(
        camera_id: int,
        model: OnvifImagingUpdateRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        return OnvifService.imaging_update(camera, model)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.get('/{camera_id}/onvif/osd', response_model=OnvifOsdInfoResponse)
def get_camera_osd(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    camera = _get_camera_or_404(camera_id)
    return OnvifService.osd_info(camera)


@cameras.post('/{camera_id}/onvif/osd', response_model=OnvifOsdInfoResponse)
def save_camera_osd(
        camera_id: int,
        model: OnvifOsdSaveRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        return OnvifService.osd_save(camera, model)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.delete('/{camera_id}/onvif/osd', response_model=OnvifOsdInfoResponse)
def delete_camera_osd(
        camera_id: int,
        model: OnvifOsdDeleteRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = _get_camera_or_404(camera_id)
    try:
        return OnvifService.osd_delete(camera, model.token)
    except OnvifError as e:
        raise HTTPException(status_code=502, detail=str(e))


@cameras.get('/{camera_id}/metrics/history')
def get_camera_metrics_history(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))],
        minutes: int = Query(default=10, ge=1, le=60),
):
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    from services.cameras.metrics_service import CameraMetricsService
    return CameraMetricsService.get_history(camera_id, minutes)


@cameras.put('/{camera_id}', response_model=CameraModelWithRelations)
def update_camera(
        model: CameraBaseModel,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    if model.location_id is not None and LocationRepository.get_location(model.location_id) is None:
        raise HTTPException(404, "Location not found")
    _validate_stream_storage(model.storage_id)
    try:
        camera = CameraRepository.update_camera(model)
    except Exception as e:
        Logger.err(f"Failed to update camera: {e}", LoggerType.CAMERAS)
        camera = None
    if camera is None:
        raise HTTPException(status_code=500, detail="Failed to update camera")
    return camera


@cameras.delete('/{camera_id}')
def delete_camera(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:delete"))]
):
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")

    WebRTCManager.close_camera_sessions(camera_id)
    stream = StreamRegistry.find_by_camera_id(camera_id)
    if stream is not None:
        try:
            stream.stop()
        except Exception as e:
            Logger.err(f"Failed to stop stream for camera {camera_id}: {e}", LoggerType.CAMERAS)
        StreamRegistry.remove_stream(stream)
        stream.unregister()

    files = CameraRepository.delete_camera(camera_id)
    if files is None:
        raise HTTPException(status_code=500, detail="Failed to delete camera")
    CameraStorage.remove_camera_files(camera, files)
    CameraMetricsService.forget(camera_id)
    return SuccessResponse(success=True)


@cameras.get('/{camera_id}', response_model=CameraModelWithRelations)
def get_camera(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]

):
    camera = CameraRepository.get_camera(camera_id)
    return camera


@cameras.get('/{camera_id}/cover')
def get_camera_cover(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))],
        width: int = Query(default=640, ge=160, le=1920),
):
    camera = CameraRepository.get_camera(camera_id)
    # stream = StreamRegistry.find_by_camera(camera)

    return CameraStorage.get_cover(
        camera=camera,
        width=width)


@cameras.put('/{camera_id}/stream')
def start_camera_stream(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    stream = StreamRegistry.find_by_camera(camera)
    if stream is None:
        raise HTTPException(status_code=404, detail="Camera stream not found")
    stream.start()
    return SuccessResponse(success=True)


@cameras.delete('/{camera_id}/stream')
def stop_camera_stream(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:delete"))]
):
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")

    stream = StreamRegistry.find_by_camera(camera)
    if stream is None:
        raise HTTPException(status_code=404, detail="Camera stream not found")

    try:
        stream.stop()
    except Exception as e:
        Logger.err(f"Failed to stop stream for camera {camera_id}: {e}", LoggerType.CAMERAS)
        raise HTTPException(status_code=500, detail="Failed to stop camera stream")

    return SuccessResponse(success=True)


@cameras.post('/{camera_id}/areas', response_model=list[CameraAreaBaseModel])
def save_camera_areas(
        camera_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        areas: list[CameraAreaBaseModel],
):
    camera = CameraRepository.get_camera(camera_id)
    saved_areas = CameraAreaRepository.save_areas_data(areas, camera)  # TODO fix concurrent queries

    return saved_areas


@cameras.delete('/{camera_id}/areas/{area_id}', response_model=list[CameraAreaBaseModel])
def delete_camera_area(
        area_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    areas = CameraAreaRepository.delete_area(area_id)
    return areas


@cameras.post('/{camera_id}/events', response_model=PaginatedResponse[CameraEventModel])
def get_camera_events(
        camera_id: int,
        params: EventsPageParams,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    camera = CameraRepository.get_camera(camera_id)
    events = CameraEventsRepository.get_events(params, camera)
    return events


def _to_local_naive(value):
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)


@cameras.post('/{camera_id}/timeline', response_model=list[CameraEventBaseModel])
def get_camera_timeline(
        camera_id: int,
        params: TimelineParams,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    camera = CameraRepository.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")
    params.start = _to_local_naive(params.start)
    params.end = _to_local_naive(params.end)
    events = CameraEventsRepository.get_timeline(params, camera)
    return events


@cameras.get('/events/{event_id}/{type}')
def get_camera_area_preview(
        event_id: int,
        type: str,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    from services.cameras.utils.cameras_helpers import resize_width
    try:
        event = CameraEventsRepository.get_event(event_id)
        if type == 'thumb':
            source = event.resized or event.original
            if not source:
                raise HTTPException(status_code=404, detail="Screenshot not found")
            cache_dir = os.path.join(os.path.dirname(source), 'thumbs')
            cache_path = os.path.join(cache_dir, f'{event.id}.jpg')
            try:
                fresh = (
                    os.path.exists(cache_path)
                    and os.path.getmtime(cache_path) >= os.path.getmtime(source)
                )
            except OSError:
                fresh = False
            if not fresh:
                frame = cv2.imread(source, cv2.IMREAD_COLOR)
                if frame is None:
                    raise HTTPException(status_code=404, detail="Screenshot not found")
                thumb = resize_width(frame, 160)
                os.makedirs(cache_dir, exist_ok=True)
                cv2.imwrite(cache_path, thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
            if not os.path.exists(cache_path):
                raise HTTPException(status_code=500, detail="Thumbnail generation failed")
            with open(cache_path, 'rb') as f:
                data = f.read()
            return Response(
                data,
                media_type='image/jpeg',
                headers={
                    'Cache-Control': 'private, max-age=86400',
                    'Content-Disposition': f'inline; filename="{event.id}.jpg"',
                },
            )
        source = event.original if type == 'original' else event.resized
        frame = cv2.imread(source, cv2.IMREAD_UNCHANGED) if source else None
        if frame is None:
            raise HTTPException(status_code=404, detail="Screenshot not found")
        success, im = cv2.imencode(ext='.jpg', img=frame)
        if not success:
            raise HTTPException(status_code=500, detail="Image encode failed")
        headers = {
            'Content-Disposition': f'inline; filename="{event.id}.jpg"',
            'Cache-Control': 'private, max-age=3600',
        }
        return Response(im.tobytes(), headers=headers, media_type='image/jpeg')
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(str(e), LoggerType.APP)
        raise HTTPException(status_code=500, detail="Failed to read event preview")
