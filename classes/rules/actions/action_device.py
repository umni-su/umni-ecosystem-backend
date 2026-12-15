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

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_base_executor import RuleBaseExecutor
from models.rule_model import NodeActionDeviceOptions


class ActionDeviceExecutor(RuleBaseExecutor):
    action_key = 'action.device'

    def execute(self):
        from classes.devices.device_manager import device_manager
        try:
            action = NodeActionDeviceOptions.model_validate(self.action_data())
        except Exception as e:
            return self.fail(f"Invalid device action options: {e}")

        operations = action.operations or []
        if not operations:
            return self.fail("No sensor operations configured")

        results = []
        errors = []
        for operation in operations:
            success = False
            try:
                if operation.op == 'set':
                    success = device_manager.set_sensor_value(operation.sensor_id, operation.value)
                elif operation.op == 'on':
                    success = device_manager.turn_on(operation.sensor_id)
                elif operation.op == 'off':
                    success = device_manager.turn_off(operation.sensor_id)
                elif operation.op == 'toggle':
                    success = device_manager.toggle(operation.sensor_id)
            except Exception as e:
                Logger.err(
                    f"Device operation {operation.op} for sensor {operation.sensor_id} failed: {e}",
                    LoggerType.RULES,
                )
                errors.append(str(e))

            results.append({
                'sensor_id': operation.sensor_id,
                'op': operation.op,
                'ok': bool(success),
            })
            if not success:
                errors.append(f"sensor {operation.sensor_id}: {operation.op}")

        all_ok = all(item['ok'] for item in results)
        if not all_ok:
            return self.fail(
                f"Device operations failed: {', '.join(errors)}",
                data={'results': results},
            )
        return self.ok(data={'results': results}, message="Device operations completed")
