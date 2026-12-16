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

from typing import Annotated

import cv2
from fastapi import APIRouter, Depends, Query
from starlette.responses import Response

from classes.auth.auth import Auth
from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.permissions.permission_decorators import register_permission, register_permission_category, \
    register_category_permissions
from classes.permissions.permission_dependency import check_permission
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
    camera = CameraRepository.add_camera(model)
    return camera


# Обязательно ДО /{camera_id}: Starlite матчит роуты в порядке регистрации,
# иначе "streams" попадает под path-параметр camera_id (typed int) -> 422.
@cameras.get('/streams')
def get_streams_as_list(
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:view"))]
):
    return StreamRegistry.get_streams_as_models()


@cameras.put('/{camera_id}', response_model=CameraModelWithRelations)
def update_camera(
        model: CameraBaseModel,
        user: Annotated[UserResponseOut, Depends(check_permission("cameras:update"))]
):
    if model.location_id is not None and LocationRepository.get_location(model.location_id) is None:
        raise HTTPException(404, "Location not found")
    _validate_stream_storage(model.storage_id)
    camera = CameraRepository.update_camera(model)
    return camera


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
    stream = StreamRegistry.find_by_camera(camera)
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


@cameras.post('/{camera_id}/timeline', response_model=list[CameraEventBaseModel])
def get_camera_timeline(
        camera_id: int,
        params: TimelineParams,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    camera = CameraRepository.get_camera(camera_id)
    events = CameraEventsRepository.get_timeline(params, camera)
    return events


@cameras.get('/events/{event_id}/{type}')
def get_camera_area_preview(
        event_id: int,
        type: str,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        event = CameraEventsRepository.get_event(event_id)
        if type == 'original':
            frame = cv2.imread(event.original, cv2.IMREAD_UNCHANGED)
        else:
            frame = cv2.imread(event.resized, cv2.IMREAD_UNCHANGED)
        success, im = cv2.imencode(ext='.jpg', img=frame)
        if success:
            headers = {'Content-Disposition': f'inline; filename="{event.id}"'}
            return Response(im.tobytes(), headers=headers, media_type='image/jpeg')
        return None
    except Exception as e:
        Logger.err(str(e), LoggerType.APP)
