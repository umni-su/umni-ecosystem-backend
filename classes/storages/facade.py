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

from typing import Any

from classes.storages.base import BaseStorageDriver
from classes.storages.drivers.local import PathStorageDriver
from classes.storages.storage_factory import StorageFactory


class StorageFacade:
    """Единая точка получения драйвера по StorageEntity/StorageModel."""

    @staticmethod
    def options_for(storage: Any) -> dict:
        options = dict(getattr(storage, 'options', None) or {})
        storage_type = getattr(storage, 'type', None) or 'local'
        # Совместимость со старыми записями: путь лежит в колонке path.
        if storage_type in ('local', 'nfs') and not options.get('path'):
            path = getattr(storage, 'path', None)
            if path:
                options['path'] = path
        return options

    @staticmethod
    def driver(storage: Any) -> BaseStorageDriver:
        storage_type = getattr(storage, 'type', None) or 'local'
        return StorageFactory.build(storage_type, StorageFacade.options_for(storage))

    @staticmethod
    def local_path(storage: Any) -> str:
        driver = StorageFacade.driver(storage)
        if not driver.has_capability('stream') or not isinstance(driver, PathStorageDriver):
            storage_type = getattr(storage, 'type', None) or 'local'
            raise ValueError(f"Storage type '{storage_type}' cannot be used for streaming")
        return driver.local_path()
