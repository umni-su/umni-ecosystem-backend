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

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from config.settings import settings

_TEMPLATE_RE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def public_event_url(event_id: int | None) -> str | None:
    """Ссылка на событие в веб-интерфейсе (hash-router фронта)."""
    base = (settings.APP_PUBLIC_URL or '').strip().rstrip('/')
    if not base or event_id is None:
        return None
    return f"{base}/#/events/{event_id}"


def public_media_url(event_id: int, kind: str) -> str | None:
    """Подписанная ссылка на медиа события (без пользовательского токена)."""
    base = (settings.APP_PUBLIC_URL or '').strip().rstrip('/')
    if not base or event_id is None:
        return None
    from classes.auth.media_tokens import build_media_token
    media_kind = kind if kind in ('screenshot', 'original', 'recording') else 'screenshot'
    exp, sig = build_media_token(event_id, media_kind)
    return (
        f"{base}{settings.API_ROOT}/events/{event_id}/media/{media_kind}"
        f"?exp={exp}&sig={sig}"
    )


class RuleArtifact(BaseModel):
    kind: str  # screenshot | recording | event
    event_id: int | None = None
    camera_id: int | None = None
    path: str | None = None
    url: str | None = None
    media_url: str | None = None
    pending: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)


class ActionOutcome(BaseModel):
    node_id: str | None = None
    action_key: str | None = None
    ok: bool = True
    skipped: bool = False
    message: str | None = None
    data: Any = None


class RuleContext(BaseModel):
    execution_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    rule_id: int | None = None
    rule_name: str = ""
    started_at: datetime = Field(default_factory=datetime.now)
    finished_at: datetime | None = None
    trigger_key: str | None = None
    trigger_entity_type: str | None = None
    trigger_entity_id: int | None = None
    trigger_data: dict[str, Any] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[RuleArtifact] = Field(default_factory=list)
    outcomes: list[ActionOutcome] = Field(default_factory=list)
    dry_run: bool = False

    def render(self, text: str | None) -> str | None:
        if text is None:
            return None

        builtins = {
            'rule.name': self.rule_name,
            'rule.id': self.rule_id,
            'execution.id': self.execution_id,
            'trigger.key': self.trigger_key,
            'trigger.entity_id': self.trigger_entity_id,
            'trigger.entity_type': self.trigger_entity_type,
        }

        def _replace(match: re.Match) -> str:
            key = match.group(1)
            if key in self.variables:
                value = self.variables[key]
            elif key in builtins:
                value = builtins[key]
            else:
                value = self._lookup(key)
            return "" if value is None else str(value)

        return _TEMPLATE_RE.sub(_replace, text)

    def _lookup(self, key: str) -> Any:
        current: Any = self.trigger_data
        for part in key.split('.'):
            if isinstance(current, dict) and part in current:
                current = current[part]
            elif hasattr(current, part):
                current = getattr(current, part)
            else:
                return None
        return current

    def add_artifact(self, artifact: RuleArtifact) -> None:
        self.artifacts.append(artifact)

    def add_outcome(self, outcome: ActionOutcome) -> None:
        self.outcomes.append(outcome)

    def artifacts_payload(self) -> list[dict[str, Any]]:
        return [item.model_dump(mode='json') for item in self.artifacts]

    def latest_event_artifact(self) -> RuleArtifact | None:
        for artifact in reversed(self.artifacts):
            if artifact.event_id is not None:
                return artifact
        return None
