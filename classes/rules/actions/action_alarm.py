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

from classes.alarms.alarm_manager import alarm_manager
from classes.rules.rule_base_executor import RuleBaseExecutor


class ActionAlarmArmExecutor(RuleBaseExecutor):
    action_key = 'action.alarm.arm'

    def execute(self):
        state = alarm_manager.arm()
        return self.ok(data=state.model_dump(mode='json'), message='Alarm armed')


class ActionAlarmDisarmExecutor(RuleBaseExecutor):
    action_key = 'action.alarm.disarm'

    def execute(self):
        state = alarm_manager.disarm()
        return self.ok(data=state.model_dump(mode='json'), message='Alarm disarmed')


class ActionAlarmTriggerExecutor(RuleBaseExecutor):
    action_key = 'action.alarm.trigger'

    def execute(self):
        latest_event = self.context.latest_event_artifact()
        state = alarm_manager.trigger(
            source_rule_id=self.context.rule_id,
            source_execution_id=self.context.execution_id,
            source_event_id=latest_event.event_id if latest_event else None,
        )
        return self.ok(data=state.model_dump(mode='json'), message='Alarm triggered')


class ActionAlarmResetExecutor(RuleBaseExecutor):
    action_key = 'action.alarm.reset'

    def execute(self):
        state = alarm_manager.reset()
        return self.ok(data=state.model_dump(mode='json'), message='Alarm reset')


# Совместимость со старыми сохранёнными правилами
class ActionAlarmOnExecutor(ActionAlarmArmExecutor):
    action_key = 'action.alarm.on'


class ActionAlarmOffExecutor(ActionAlarmDisarmExecutor):
    action_key = 'action.alarm.off'
