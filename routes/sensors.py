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

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Body, Form, HTTPException, UploadFile
from fastapi.params import Query

from classes.auth.auth import Auth
from classes.charts.chart_sensor_history import SensorHistoryChart
from classes.devices.device_manager import device_manager
from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum

from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.device_storage import device_storage
from models.pagination_model import PageParams
from models.sensor_history_model import SearchHistoryModel, SensorHistoryModel
from models.sensor_model import SensorModelWithHistory, SensorUpdateModel, SensorPayload, SensorModel, \
    SensorModelWithDevice, SensorUpdateModelUi
from repositories.sensor_history_repository import SensorHistoryRepository
from repositories.sensor_repository import SensorRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut

sensors = APIRouter(
    prefix='/sensors',
    tags=['sensors']
)


@sensors.get('/types')
def get_sensor_types(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return DeviceSensorTypeEnum.get_ui_schema()


@sensors.get('/{sensor_id}')
def get_sensor(
        sensor_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    sensor = SensorRepository.get_sensor(sensor_id)
    return sensor


@sensors.post('', description="Find sensor with device data by term")
def find_sensors_by_term(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        params: PageParams,
):
    try:
        return SensorRepository.find_sensors(
            params=params
        )
    except Exception as e:
        raise HTTPException(
            status_code=404,
            detail='Sensors not found'
        )


@sensors.patch('/{sensor_id}')
def update_sensor(
        sensor_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        visible_name: Annotated[Optional[str], Form()] = None,
        cover: UploadFile | None = None,
):
    model = SensorUpdateModelUi(id=sensor_id, visible_name=visible_name or None, photo=cover)
    return SensorRepository.update_sensor(model)


@sensors.post('/{sensor_id}/history')
def get_sensors_history(
        sensor_id: int,
        body: Annotated[SearchHistoryModel, Body()],
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    sensor = SensorRepository.get_sensor(sensor_id)
    if sensor is None:
        raise HTTPException(
            status_code=404,
            detail=_('Sensors not found')
        )
    try:
        return SensorHistoryChart(sensor).build(body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        Logger.err(str(e), LoggerType.APP)
        raise HTTPException(
            status_code=400,
            detail=_('Error getting sensors history')
        )


@sensors.get('/{sensor_id}/cover/{width}', description="Get sensor cover")
def get_sensor_cover(
        sensor_id: int,
        width: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        sensor = SensorRepository.get_sensor(sensor_id)
        return device_storage.sensor_cover_response(sensor, width=width)

    except Exception as e:
        raise HTTPException(
            status_code=404,
            detail='Sensors not found'
        )


@sensors.post("/{sensor_id}/set")
async def set_sensor_value(
        sensor_id: int,
        payload: SensorPayload,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)]
):
    """Установить значение сенсора"""
    try:
        sensor = SensorRepository.get_sensor(sensor_id)
        if isinstance(sensor, SensorModelWithDevice):
            success = device_manager.set_sensor_value(
                sensor_id=sensor_id,
                value=payload.value,
            )
            return SuccessResponse(success=success)
    except Exception as e:
        raise HTTPException(400, str(e))


@sensors.post("/{sensor_id}/turn_on")
async def turn_on(
        sensor_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)]
):
    return {"success": device_manager.turn_on(sensor_id)}


@sensors.post("/{sensor_id}/turn_off")
async def turn_off(
        sensor_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)]
):
    return {"success": device_manager.turn_off(sensor_id)}


@sensors.post("/{sensor_id}/toggle")
async def toggle(
        sensor_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)]
):
    return {"success": device_manager.toggle(sensor_id)}
