#  Copyright (C) 2025 Mikhail Sazanov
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
from typing import Optional

from pydantic import BaseModel, field_serializer


class CameraRecordingModel(BaseModel):
    id: int | None = None
    camera_id: int | None = None
    start: datetime | None = None
    end: datetime | None = None
    duration: Optional[float] = None
    path: str | None = None

    @field_serializer('start', 'end')
    def serialize_local_datetime(self, value: datetime | None):
        if value is not None and value.tzinfo is None:
            return value.astimezone()
        return value
