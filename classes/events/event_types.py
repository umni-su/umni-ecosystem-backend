# Copyright (C) 2025 Mikhail Sazanov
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

from enum import StrEnum


class EventType(StrEnum):
    DEVICE_ONLINE = "device.online"
    DEVICE_OFFLINE = "device.offline"
    CAMERA_ONLINE = "camera.online"
    CAMERA_OFFLINE = "camera.offline"
    DEVICE_CHANGE_STATE = "device.change.state"
    SENSOR_CHANGE_STATE = "sensor.change.state"
    SENSOR_SET_STATE = "sensor.set.state"
    RULE_EXECUTED = "rule.executed"
    MOTION_START = "motion.start"
    MOTION_END = "motion.end"
    ALARM_ARMED = "alarm.armed"
    ALARM_DISARMED = "alarm.disarmed"
    ALARM_TRIGGERED = "alarm.triggered"
    ALARM_RESET = "alarm.reset"
    STORAGE_ONLINE = "storage.online"
    STORAGE_OFFLINE = "storage.offline"
