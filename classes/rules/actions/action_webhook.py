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

import hashlib
import hmac
import json
import time
from datetime import datetime
from urllib.parse import urlparse

import httpx

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_base_executor import RuleBaseExecutor
from models.rule_model import NodeActionWebhookOptions


class ActionWebhookExecutor(RuleBaseExecutor):
    def execute(self):
        try:
            action = NodeActionWebhookOptions.model_validate(self.action_data())
        except Exception as e:
            return self.fail(f"Invalid webhook options: {e}")

        if not action.url:
            return self.fail("Webhook URL is empty")
        parsed = urlparse(action.url)
        if parsed.scheme not in ('http', 'https'):
            return self.fail("Webhook URL must start with http:// or https://")

        method = (action.method or 'POST').upper()
        if method not in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'):
            return self.fail(f"Unsupported webhook method: {method}")

        if action.body_mode == 'template' and action.body:
            body_text = self.context.render(action.body) or ''
        else:
            payload = self.build_envelope(action)
            body_text = json.dumps(payload, ensure_ascii=False)

        content = body_text.encode('utf-8') if method != 'GET' else None
        headers = {
            'Content-Type': 'application/json',
            'User-Agent': 'UMNI-Automation/1',
            'X-UMNI-Execution-Id': self.context.execution_id,
            'X-UMNI-Rule-Id': str(self.context.rule_id or ''),
            'X-UMNI-Event': str(self.context.trigger_key or ''),
            'X-UMNI-Timestamp': str(int(time.time())),
        }
        if content is not None and action.secret:
            signature = hmac.new(
                action.secret.encode('utf-8'),
                content,
                hashlib.sha256,
            ).hexdigest()
            headers['X-UMNI-Signature'] = f'sha256={signature}'
        if action.headers:
            headers.update({str(k): str(v) for k, v in action.headers.items()})

        attempts = 1 + max(0, action.retries)
        last_error = None
        status_code = None
        for attempt in range(attempts):
            try:
                with httpx.Client(timeout=action.timeout, follow_redirects=True) as client:
                    response = client.request(
                        method,
                        action.url,
                        content=content,
                        headers=headers,
                    )
                status_code = response.status_code
                if 200 <= status_code < 300:
                    return self.ok(
                        data={'status': status_code, 'attempts': attempt + 1},
                        message=f"Webhook sent ({status_code})",
                    )
                last_error = f"HTTP {status_code}: {response.text[:200]}"
                if status_code < 500:
                    break
            except Exception as e:
                last_error = str(e)
            if attempt < attempts - 1:
                time.sleep(min(2 ** attempt * 0.5, 5))

        Logger.err(f"Webhook failed for {action.url}: {last_error}", LoggerType.RULES)
        return self.fail(last_error or 'Webhook request failed', data={'status': status_code})

    def build_envelope(self, action: NodeActionWebhookOptions) -> dict:
        return {
            'version': 1,
            'id': self.context.execution_id,
            'event': 'rule.triggered',
            'timestamp': datetime.now().isoformat(),
            'rule': {
                'id': self.context.rule_id,
                'name': self.context.rule_name,
            },
            'trigger': {
                'key': self.context.trigger_key,
                'entity': {
                    'type': self.context.trigger_entity_type,
                    'id': self.context.trigger_entity_id,
                },
                'data': self.context.trigger_data,
            },
            'artifacts': self.context.artifacts_payload(),
            'variables': self.context.variables,
        }
