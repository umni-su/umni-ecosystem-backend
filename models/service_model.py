#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  #
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class ServiceStatusModel(BaseModel):
    name: str
    title: str
    description: str = ''
    autorun: bool = True
    status: str
    healthy: bool
    status_detail: Optional[str] = None
    started_at: Optional[datetime] = None
    uptime_seconds: Optional[int] = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class ServicesResponseModel(BaseModel):
    ready: bool
    services: list[ServiceStatusModel] = Field(default_factory=list)
