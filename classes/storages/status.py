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

from dataclasses import dataclass, replace
from datetime import datetime
from threading import RLock


@dataclass
class StorageStatus:
    online: bool | None = None
    last_error: str | None = None
    checked_at: datetime | None = None
    usage: dict | None = None
    usage_checked_at: datetime | None = None


class StorageStatusRegistry:
    """Рантайм-состояние хранилищ (не пишется в БД)."""
    _items: dict[int, StorageStatus] = {}
    _lock = RLock()

    @classmethod
    def get(cls, storage_id: int) -> StorageStatus | None:
        with cls._lock:
            status = cls._items.get(storage_id)
            return replace(status) if status else None

    @classmethod
    def update(
        cls,
        storage_id: int,
        online: bool,
        error: str | None = None,
        usage: dict | None = None,
        usage_checked_at: datetime | None = None,
    ) -> tuple[StorageStatus, StorageStatus | None]:
        with cls._lock:
            previous = cls._items.get(storage_id)
            previous_copy = replace(previous) if previous else None
            status = StorageStatus(
                online=online,
                last_error=error,
                checked_at=datetime.now(),
                usage=usage,
                usage_checked_at=usage_checked_at,
            )
            cls._items[storage_id] = status
            return replace(status), previous_copy

    @classmethod
    def remove(cls, storage_id: int) -> None:
        with cls._lock:
            cls._items.pop(storage_id, None)
