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

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_base_executor import RuleBaseExecutor
from models.notification_queue_model import NotificationQueueCreateModel
from models.rule_model import NodeActionNotificationOptions
from repositories.notification_queue_repository import NotificationQueueRepository
from repositories.rules_repository import RulesRepository


class ActionNotificationExecutor(RuleBaseExecutor):
    def execute(self):
        try:
            action = NodeActionNotificationOptions.model_validate(self.action_data())
        except Exception as e:
            return self.fail(f"Invalid notification options: {e}")

        if not action.notification_id:
            return self.fail("Notification is not selected")

        recipients = [to for to in (action.to or []) if to]
        if not recipients:
            return self.fail("Notification recipients are empty")

        rule_name = self.context.rule_name
        try:
            rule = RulesRepository.get_rule(self.node.rule_id or self.context.rule_id)
            if rule and rule.name:
                rule_name = rule.name
        except Exception:
            pass

        subject = self.context.render(action.subject or '') or ''
        message = self.context.render(action.message or '') or ''
        full_subject = f'[RULE: {rule_name}] {subject}'.strip()

        queue_options = {
            'execution_id': self.context.execution_id,
            'rule_id': self.context.rule_id,
            'attach': action.attach,
            'event_id': self.context.latest_event_artifact().event_id
            if self.context.latest_event_artifact() else None,
            'artifacts': self.context.artifacts_payload() if action.attach != 'none' else [],
        }

        created = 0
        errors = []
        for to in recipients:
            try:
                item = NotificationQueueRepository.create_queue_item(
                    NotificationQueueCreateModel(
                        notification_id=action.notification_id,
                        to=to,
                        subject=full_subject,
                        message=message,
                        options=queue_options,
                    )
                )
                if item is not None:
                    created += 1
                    Logger.info(f"Notification queued: {item.id}", LoggerType.RULES)
                else:
                    errors.append(to)
            except Exception as e:
                errors.append(to)
                Logger.err(f"Failed to create notification queue item: {e}", LoggerType.RULES)

        if created == 0:
            return self.fail(f"Failed to queue notifications for: {', '.join(errors)}")
        return self.ok(
            data={'created': created, 'recipients': recipients},
            message=f"Queued {created} notification(s)",
        )
