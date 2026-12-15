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
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from classes.auth.auth import Auth
from classes.devices.device_manager import device_manager
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.device_storage import device_storage
from config.dependencies import get_ecosystem
from models.device_model import DeviceUpdateModel
from models.device_model_relations import DeviceModelWithRelations
from repositories.device_repository import DeviceRepository
from repositories.location_repository import LocationRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut

devices = APIRouter(
    prefix='/devices',
    tags=['devices']
)

UMNI_PLUGIN_NAME = 'umni_devices'


class DeviceTokenRequest(BaseModel):
    token: str = Field(min_length=11, max_length=128)
    ip: str | None = Field(None, description="IP устройства (нужен, если сервер ещё не знает устройство)")
    ips: list[str] | None = Field(None, description="Все известные IPv4 устройства (eth+wifi)")


@devices.get('', response_model=list[DeviceModelWithRelations])
def get_devices(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        device_list: list[DeviceModelWithRelations] = DeviceRepository.get_devices()
        return device_list

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


@devices.get('/{device_id}', response_model=DeviceModelWithRelations)
def get_device(
        device_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        device: DeviceModelWithRelations = DeviceRepository.get_device(device_id)
        return device

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


@devices.get('/{device_id}/locate', response_model=SuccessResponse)
def get_device(
        device_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        success = device_manager.locate_device(device_id)
        return SuccessResponse(success=success)

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


'''
Save device
'''


@devices.patch('/{device_id}', response_model=DeviceModelWithRelations)
def update_device(
        device_id: int,
        model: DeviceUpdateModel,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        if 'location_id' in model.model_fields_set and model.location_id is not None:
            if LocationRepository.get_location(model.location_id) is None:
                raise HTTPException(404, "Location not found")
        device: DeviceModelWithRelations = DeviceRepository.update_device(device_id, model)
        if device is None:
            raise HTTPException(404, "Device not found")
        return device

    except HTTPException:
        raise
    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


@devices.put('/{external_id}/token')
def bind_device_token(
        external_id: str,
        body: DeviceTokenRequest,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    """
    Привязать админский токен UMNI-устройства (передаётся из umni-uni tool).
    Токен проверяется HMAC-запросом systeminfo, hostname должен совпасть с external_id.
    Если устройства ещё нет в базе — оно регистрируется.
    """
    if not external_id or external_id.strip().lower() == 'unknown':
        raise HTTPException(422, "Device has no valid hostname (external_id)")

    device = DeviceRepository.get_device_by_external_id(external_id)
    if device is not None and (device.plugin is None or device.plugin.name != UMNI_PLUGIN_NAME):
        raise HTTPException(400, "Device is not a UMNI device")

    plugin_service = get_ecosystem().service_runner.get_service_by_name('plugins')
    plugin = plugin_service.get_plugin_by_name(UMNI_PLUGIN_NAME)
    if plugin is None:
        raise HTTPException(503, "UMNI devices plugin is not running")

    result = plugin.bind_token(external_id, body.token, ip=body.ip, ips=body.ips)
    state = result['state']
    if state == 'ok':
        return {'external_id': external_id, 'auth': state, 'created': result['created']}
    if state == 'mismatch':
        raise HTTPException(409, "Device hostname does not match external_id")
    if state == 'required':
        raise HTTPException(422, "Token rejected by device. Check the token and the device clock (NTP)")
    tried = ', '.join(result.get('tried') or []) or 'no known address'
    raise HTTPException(503, f"Device is offline (tried: {tried})")


@devices.delete('/{device_id}')
def delete_device(
        device_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        res = DeviceRepository.delete_device(device_id)
        return SuccessResponse(success=res)

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


@devices.post('/{device_id}/cover')
def update_device_cover(
        device_id: int,
        cover: UploadFile,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        device: DeviceModelWithRelations = DeviceRepository.upload_device_cover(device_id, cover)
        return device

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)


@devices.get('/{device_id}/cover/{width}')
def update_device_cover(
        device_id: int,
        width: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        device: DeviceModelWithRelations = DeviceRepository.get_device(device_id)
        return device_storage.cover_response(device, width)

    except Exception as e:
        Logger.err(str(e), LoggerType.APP)
