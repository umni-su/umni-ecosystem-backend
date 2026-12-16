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

from typing import Optional

from pydantic import BaseModel, Field

from classes.widgets.base import (
    WidgetContext,
    WidgetOptions,
    WidgetProvider,
    WidgetUnavailableError,
)


class StorageUsageOptions(WidgetOptions):
    storage_id: Optional[int] = Field(
        default=None,
        description='Storage (empty = all)',
        json_schema_extra={'source': 'storages'}
    )


class StorageUsageProvider(WidgetProvider):
    type = 'core.storage.usage'
    title = 'Storage usage'
    description = 'Storage status and used space'
    category = 'storage'
    render = 'table'
    icon = 'mdi-database-outline'
    options_model = StorageUsageOptions
    refresh_ms = 5000
    cache_ttl_ms = 3000
    default_w = 6
    default_h = 3
    min_w = 4
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from classes.storages.status import StorageStatusRegistry
        from repositories.storage_repository import StorageRepository

        storages = StorageRepository.get_storages()
        if options.storage_id is not None:
            storages = [storage for storage in storages if storage.id == options.storage_id]
            if not storages:
                raise WidgetUnavailableError('Storage not found')
        rows = []
        for storage in storages:
            status = StorageStatusRegistry.get(storage.id) if storage.id is not None else None
            usage = status.usage if status else None
            rows.append({
                'name': storage.name,
                'type': storage.type,
                'online': status.online if status else None,
                'used': usage.get('used') if usage else None,
                'total': usage.get('total') if usage else None,
                'usage': usage.get('percent') if usage else None,
            })
        result = {
            'columns': [
                {'key': 'name', 'label': 'Storage'},
                {'key': 'type', 'label': 'Type'},
                {'key': 'online', 'label': 'Status', 'format': 'online'},
                {'key': 'used', 'label': 'Used', 'format': 'bytes'},
                {'key': 'total', 'label': 'Total', 'format': 'bytes'},
                {'key': 'usage', 'label': 'Usage', 'format': 'progress'},
            ],
            'rows': rows,
        }
        if options.storage_id is not None and rows:
            result['title'] = rows[0]['name']
        return result
