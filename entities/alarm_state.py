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
from typing import Optional

from sqlmodel import DateTime, Field, SQLModel


class AlarmStateEntity(SQLModel, table=True):
    """Единственная строка (id=1) с состоянием сигнализации."""
    __tablename__ = "alarm_state"

    id: int = Field(default=1, primary_key=True)
    armed: bool = Field(default=False, nullable=False)
    triggered: bool = Field(default=False, nullable=False)
    triggered_at: Optional[datetime] = Field(default=None, nullable=True, sa_type=DateTime)
    source_rule_id: Optional[int] = Field(default=None, nullable=True)
    source_execution_id: Optional[str] = Field(default=None, nullable=True)
    source_event_id: Optional[int] = Field(default=None, nullable=True)
    updated_at: datetime = Field(
        default_factory=datetime.now,
        nullable=False,
        sa_type=DateTime,
    )
