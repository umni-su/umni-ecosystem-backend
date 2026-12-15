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

from pydantic import BaseModel, field_serializer


class DeviceModelMain(BaseModel):
    id: int | None = None
    name: str | None = None
    title: str | None = None
    description: str | None = None
    online: bool | None = None
    external_id: str | None = None


class DeviceModel(DeviceModelMain):
    location_id: int | None = None
    plugin_id: int | None = None
    photo: str | None = None
    type: str | None = None
    uptime: int | None = None
    free_heap: int | None = None
    total_heap: int | None = None
    fw_ver: str | None = None
    capabilities: list[str] | None = None
    meta: dict | None = None
    last_sync: datetime | None = None
    created: datetime | None = None
    updated: datetime | None = None

    @field_serializer('meta')
    def mask_secrets(self, meta: dict | None):
        """Токены плагинов никогда не отдаём в API (внутри кода meta читается как обычно)."""
        umni = (meta or {}).get('umni')
        if isinstance(umni, dict) and umni.get('api_token'):
            return {**meta, 'umni': {**umni, 'api_token': '********'}}
        return meta


class DeviceUpdateModel(BaseModel):
    id: int | None = None
    title: str | None = None
    location_id: int | None = None
