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

from typing import Any, Dict, Type

from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.base import BaseStorageDriver


class StorageFactory:
    """Реестр типов хранилищ (по аналогии с NotificationFactory)."""
    _drivers: Dict[str, Type[BaseStorageDriver]] = {}

    @classmethod
    def register(cls, driver_class: Type[BaseStorageDriver]) -> None:
        storage_type = getattr(driver_class, 'type', None)
        if not storage_type:
            raise ValueError(f"Storage driver {driver_class.__name__} must define type")
        if storage_type in cls._drivers:
            raise ValueError(f"Storage type '{storage_type}' already registered")
        cls._drivers[storage_type] = driver_class
        Logger.debug(f"Registered storage driver: {storage_type}", LoggerType.STORAGES)

    @classmethod
    def get(cls, storage_type: str) -> Type[BaseStorageDriver] | None:
        return cls._drivers.get(storage_type)

    @classmethod
    def types(cls) -> Dict[str, Type[BaseStorageDriver]]:
        return dict(cls._drivers)

    @classmethod
    def capabilities_for(cls, storage_type: str) -> set[str]:
        driver_class = cls.get(storage_type)
        return set(driver_class.capabilities) if driver_class else set()

    @classmethod
    def build(cls, storage_type: str, options: Dict[str, Any]) -> BaseStorageDriver:
        driver_class = cls.get(storage_type)
        if driver_class is None:
            raise ValueError(f"Unknown storage type: {storage_type}")
        options_model = driver_class.options_model(**options)
        return driver_class(options_model)

    @classmethod
    def get_type_info(cls, storage_type: str) -> Dict[str, Any] | None:
        driver_class = cls.get(storage_type)
        if driver_class is None:
            return None
        return {
            "type": driver_class.type,
            "name": _(driver_class.name),
            "description": _(driver_class.description),
            "capabilities": sorted(driver_class.capabilities),
            "options_schema": driver_class.options_model.get_options_schema(),
        }

    @classmethod
    def list_types(cls) -> list[Dict[str, Any]]:
        return [
            cls.get_type_info(storage_type)
            for storage_type in cls._drivers
        ]


from classes.storages.drivers.local import LocalStorageDriver
from classes.storages.drivers.nfs import NfsStorageDriver
from classes.storages.drivers.s3 import S3StorageDriver
from classes.storages.drivers.ftp import FtpStorageDriver

StorageFactory.register(LocalStorageDriver)
StorageFactory.register(NfsStorageDriver)
StorageFactory.register(S3StorageDriver)
StorageFactory.register(FtpStorageDriver)
