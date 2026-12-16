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
    from entities.dashboard_widget import DashboardWidgetEntity


class DashboardBase:
    name: str = Field(index=True)
    slug: str = Field(index=True, unique=True)
    description: str | None = Field(default=None, nullable=True)
    is_default: bool = Field(default=False, index=True)
    active: bool = Field(default=True)
    options: Optional[dict] = Field(
        sa_type=JSON,
        default=None,
        nullable=True
    )


class DashboardEntity(
    TimeStampMixin,
    DashboardBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'dashboards'

    widgets: list["DashboardWidgetEntity"] = Relationship(
        back_populates="dashboard",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "order_by": "DashboardWidgetEntity.sort_order",
            "passive_deletes": True
        }
    )

    def __repr__(self):
        return f"<Dashboard {self.id} {self.slug}>"
