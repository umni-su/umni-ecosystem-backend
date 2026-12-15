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

import operator

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_base_executor import RuleBaseExecutor
from classes.rules.rule_conditions import (
    RuleAvailability,
    RuleConditionGroupKey,
    RuleOperand,
    RuleConditionKey
)
from models.rule_model import NodeConditionOptions, NodeConditionComparison, NodeConditionState
from models.ui_models import UiListItem
from repositories.camera_repository import CameraRepository
from repositories.device_repository import DeviceRepository
from repositories.sensor_repository import SensorRepository
from services.cameras.classes.stream_registry import StreamRegistry

operators = {
    '>': operator.gt,
    '<': operator.lt,
    '>=': operator.ge,
    '<=': operator.le,
    '==': operator.eq,
    '!=': operator.ne
}


class RuleConditionExecutor(RuleBaseExecutor):
    def __init__(self, node, context=None, **kwargs):
        super().__init__(node, context=context)

    @staticmethod
    def _combine(operand: str, results: list[bool]) -> bool:
        if not results:
            return False
        if operand == RuleOperand.AND.value:
            return all(results)
        if operand == RuleOperand.OR.value:
            return any(results)
        if operand == RuleOperand.NOT.value:
            return not any(results)
        return False

    def execute(self):
        options = self.node.data.options if self.node.data else None
        if not isinstance(options, NodeConditionOptions):
            return False
        conditions = options.conditions or []
        if not conditions:
            return False

        for condition in conditions:
            condition_result = False
            items = condition.items or []

            if condition.group == RuleConditionGroupKey.AVAILABILITY.value:
                if condition.key == RuleConditionKey.AVAILABILITY_DEVICE.value:
                    condition_result = self.availability_device(
                        operand=condition.operand,
                        state=condition.action.state if condition.action else None,
                        items=items
                    )
                elif condition.key == RuleConditionKey.AVAILABILITY_CAMERA.value:
                    condition_result = self.availability_camera(
                        operand=condition.operand,
                        state=condition.action.state if condition.action else None,
                        items=items
                    )
                elif condition.key == RuleConditionKey.AVAILABILITY_SENSOR.value:
                    condition_result = self.availability_sensor(
                        operand=condition.operand,
                        state=condition.action.state if condition.action else None,
                        items=items
                    )
            elif condition.group == RuleConditionGroupKey.IS.value:
                if condition.key == RuleConditionKey.IS_SENSOR_VALUE.value:
                    condition_result = self.comparison_sensor(
                        operand=condition.operand,
                        action=condition.action,
                        items=items
                    )
                elif condition.key == RuleConditionKey.IS_STORAGE_SIZE.value:
                    condition_result = self.comparison_storage(
                        operand=condition.operand,
                        action=condition.action,
                        items=items
                    )
            elif condition.group == RuleConditionGroupKey.STATE.value:
                if condition.key == RuleConditionKey.STATE_CAMERA_RECORDING.value:
                    expected = True
                    if isinstance(condition.action, NodeConditionState):
                        expected = condition.action.recording
                    condition_result = self.state_camera_recording(
                        operand=condition.operand,
                        items=items,
                        expected=expected
                    )

            if not condition_result:
                return False
        return True

    @staticmethod
    def _is_online(state) -> bool:
        return state in (RuleAvailability.ONLINE, RuleAvailability.ONLINE.value, True, 1, '1')

    @classmethod
    def availability_device(cls, operand: str, state, items: list[UiListItem]):
        online = cls._is_online(state)
        results = []
        for item in items:
            device = DeviceRepository.get_device(item.id)
            results.append(bool(device and device.online == online))
        return cls._combine(operand, results)

    @classmethod
    def availability_camera(cls, operand: str, state, items: list[UiListItem]):
        online = cls._is_online(state)
        results = []
        for item in items:
            camera = CameraRepository.get_camera(item.id)
            results.append(bool(camera and camera.online == online))
        return cls._combine(operand, results)

    @classmethod
    def availability_sensor(cls, operand: str, state, items: list[UiListItem]):
        online = cls._is_online(state)
        results = []
        for item in items:
            sensor = SensorRepository.get_sensor(sensor_id=item.id)
            results.append(bool(sensor and sensor.device and sensor.device.online == online))
        return cls._combine(operand, results)

    @classmethod
    def comparison_sensor(cls, operand: str, action, items: list[UiListItem]):
        results = []
        if action is None:
            return False
        for item in items:
            sensor = SensorRepository.get_sensor(item.id)
            if sensor is None or sensor.value is None:
                results.append(False)
                continue
            try:
                result = cls._compare(sensor.value, action.operator, action.value)
            except Exception as e:
                Logger.warn(f"Failed to compare sensor {item.id}: {e}", LoggerType.RULES)
                result = False
            results.append(result)
        return cls._combine(operand, results)

    @staticmethod
    def _compare(left, op, right) -> bool:
        if op in ('==', '!='):
            try:
                lv, rv = float(left), float(right)
            except (TypeError, ValueError):
                lv, rv = str(left), str(right)
            return operators[op](lv, rv)
        if right is None:
            return False
        return operators[op](float(left), float(right))

    @classmethod
    def state_camera_recording(
            cls,
            operand: str,
            items: list[UiListItem],
            expected: bool = True,
    ):
        results = []
        for item in items:
            stream = StreamRegistry.find_by_camera_id(item.id)
            recording_now = bool(
                stream and (stream.write or stream.is_rule_recording_active())
            )
            results.append(recording_now == expected)
        return cls._combine(operand, results)

    @classmethod
    def comparison_storage(cls, operand: str, action, items: list[UiListItem]):
        # TODO: реализовать сравнение свободного места/размера хранилищ
        return False
