# Copyright (C) 2026 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Annotated
from fastapi import APIRouter, Depends

from classes.alarms.alarm_manager import alarm_manager
from classes.auth.auth import Auth
from models.alarm_model import AlarmStateModel
from responses.user import UserResponseOut

alarm = APIRouter(
    prefix='/alarm',
    tags=['alarm']
)


@alarm.get('', response_model=AlarmStateModel)
def get_alarm_state(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return alarm_manager.get_state()


@alarm.post('/arm', response_model=AlarmStateModel)
def arm_alarm(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return alarm_manager.arm()


@alarm.post('/disarm', response_model=AlarmStateModel)
def disarm_alarm(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return alarm_manager.disarm()


@alarm.post('/trigger', response_model=AlarmStateModel)
def trigger_alarm(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return alarm_manager.trigger()


@alarm.post('/reset', response_model=AlarmStateModel)
def reset_alarm(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return alarm_manager.reset()
