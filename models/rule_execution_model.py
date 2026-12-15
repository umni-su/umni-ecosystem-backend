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

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class RuleExecutionModel(BaseModel):
    id: int
    execution_id: str
    rule_id: int
    trigger_key: Optional[str] = None
    entity_type: Optional[str] = None
    entity_id: Optional[int] = None
    status: str = 'running'
    dry_run: bool = False
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    outcomes: Optional[list[dict[str, Any]]] = None
    artifacts: Optional[list[dict[str, Any]]] = None
    variables: Optional[dict[str, Any]] = None
