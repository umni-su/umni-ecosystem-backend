#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON
from sqlmodel import Field, Relationship

from entities.mixins.created_updated import TimeStampMixin
from entities.mixins.id_column import IdColumnMixin

if TYPE_CHECKING:
    from entities.dashboard import DashboardEntity


class DashboardWidgetBase:
    dashboard_id: int | None = Field(
        default=None,
        index=True,
        foreign_key="dashboards.id",
        ondelete="CASCADE"
    )
    type: str = Field(index=True)
    title: str | None = Field(default=None, nullable=True)
    options: Optional[dict] = Field(
        sa_type=JSON,
        default=None,
        nullable=True
    )
    x: int = Field(default=0, ge=0)
    y: int = Field(default=0, ge=0)
    w: int = Field(default=4, ge=1, le=12)
    h: int = Field(default=3, ge=1)
    visible: bool = Field(default=True)
    sort_order: int = Field(default=0)


class DashboardWidgetEntity(
    TimeStampMixin,
    DashboardWidgetBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'dashboard_widgets'

    dashboard: Optional["DashboardEntity"] = Relationship(
        back_populates="widgets"
    )

    def __repr__(self):
        return f"<DashboardWidget {self.id} {self.type}>"
