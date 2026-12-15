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

from classes.rules.rule_base_executor import RuleBaseExecutor
from models.rule_model import NodeActionCameraOptions


class ActionCameraExecutor(RuleBaseExecutor):
    action_key = 'action.camera'

    def execute(self):
        from services.cameras.classes.camera_rule_actions import CameraRuleActions
        try:
            action = NodeActionCameraOptions.model_validate(self.action_data())
        except Exception as e:
            return self.fail(f"Invalid camera action options: {e}")

        if not action.cameras:
            return self.fail("No cameras selected")
        operations = action.operations or []
        if not operations:
            return self.fail("No camera operations configured")

        results = []
        errors = []
        for camera_id in action.cameras:
            for operation in operations:
                if operation.op == 'screenshot':
                    ok, message, artifact = CameraRuleActions.screenshot(camera_id)
                    artifacts = [artifact] if artifact else []
                elif operation.op == 'record':
                    ok, message, artifacts = CameraRuleActions.record(camera_id, operation.duration)
                else:
                    ok, message, artifacts = False, f"Unknown camera operation: {operation.op}", []

                for artifact in artifacts:
                    self.context.add_artifact(artifact)
                    if artifact.event_id is not None:
                        self.context.variables['event.id'] = artifact.event_id
                        if artifact.url:
                            self.context.variables['event.url'] = artifact.url

                results.append({
                    'camera_id': camera_id,
                    'op': operation.op,
                    'ok': ok,
                    'message': message,
                })
                if not ok:
                    errors.append(message)

        data = {'results': results}
        if errors:
            return self.fail('; '.join(errors), data=data)
        return self.ok(data=data, message='Camera operations completed')
