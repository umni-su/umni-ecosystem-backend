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

from sqlalchemy import JSON
from sqlmodel import DateTime, Field, SQLModel

from entities.mixins.id_column import IdColumnMixin


class RuleExecutionEntity(IdColumnMixin, SQLModel, table=True):
    __tablename__ = "rule_executions"

    execution_id: str = Field(index=True, nullable=False)
    rule_id: int = Field(
        index=True,
        nullable=False,
        foreign_key="rules.id",
        ondelete="CASCADE",
    )
    trigger_key: Optional[str] = Field(default=None, index=True, nullable=True)
    entity_type: Optional[str] = Field(default=None, nullable=True)
    entity_id: Optional[int] = Field(default=None, index=True, nullable=True)
    status: str = Field(default="running", index=True, nullable=False)
    dry_run: bool = Field(default=False, index=True, nullable=False)
    started_at: datetime = Field(
        default_factory=datetime.now,
        index=True,
        nullable=False,
        sa_type=DateTime,
    )
    finished_at: Optional[datetime] = Field(default=None, nullable=True, sa_type=DateTime)
    duration_ms: Optional[int] = Field(default=None, nullable=True)
    error: Optional[str] = Field(default=None, nullable=True)
    outcomes: Optional[Any] = Field(default=None, nullable=True, sa_type=JSON)
    artifacts: Optional[Any] = Field(default=None, nullable=True, sa_type=JSON)
    variables: Optional[Any] = Field(default=None, nullable=True, sa_type=JSON)
