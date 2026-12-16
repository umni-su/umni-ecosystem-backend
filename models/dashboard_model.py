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

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class DashboardBaseModel(BaseModel):
    name: str
    slug: str
    description: str | None = None
    is_default: bool = False
    active: bool = True
    options: dict[str, Any] | None = None


class DashboardCreateModel(DashboardBaseModel):
    pass


class DashboardUpdateModel(DashboardBaseModel):
    pass


class DashboardWidgetBaseModel(BaseModel):
    type: str
    title: str | None = None
    options: dict[str, Any] | None = None
    x: int | None = Field(default=None, ge=0)
    y: int | None = Field(default=None, ge=0)
    w: int | None = Field(default=None, ge=1, le=12)
    h: int | None = Field(default=None, ge=1)
    visible: bool = True
    sort_order: int | None = None


class DashboardWidgetCreateModel(DashboardWidgetBaseModel):
    pass


class DashboardWidgetUpdateModel(BaseModel):
    type: str | None = None
    title: str | None = None
    options: dict[str, Any] | None = None
    x: int | None = Field(default=None, ge=0)
    y: int | None = Field(default=None, ge=0)
    w: int | None = Field(default=None, ge=1, le=12)
    h: int | None = Field(default=None, ge=1)
    visible: bool | None = None
    sort_order: int | None = None


class DashboardWidgetModel(BaseModel):
    id: Optional[int] = None
    dashboard_id: Optional[int] = None
    type: str
    title: str | None = None
    options: dict[str, Any] | None = None
    x: int = 0
    y: int = 0
    w: int = 4
    h: int = 3
    visible: bool = True
    sort_order: int = 0


class DashboardModel(BaseModel):
    id: Optional[int] = None
    name: str
    slug: str
    description: str | None = None
    is_default: bool = False
    active: bool = True
    options: dict[str, Any] | None = None
    widgets: list[DashboardWidgetModel] = []
    created: datetime | None = None
    updated: datetime | None = None


class DashboardLayoutItemModel(BaseModel):
    id: int
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(ge=1, le=12)
    h: int = Field(ge=1)
    visible: bool = True
    sort_order: int = 0


class DashboardDataRequestModel(BaseModel):
    widget_ids: list[int] | None = None


class DashboardWidgetDataModel(BaseModel):
    widget_id: int
    state: str = 'ok'
    updated_at: datetime
    render: str | None = None
    refresh_ms: int | None = None
    data: Any = None
    error: str | None = None
