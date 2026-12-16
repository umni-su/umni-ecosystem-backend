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

import os

import psutil
from pydantic import Field

from classes.l10n.l10n import _
from classes.storages.base import BaseStorageDriver, StorageOptionsBaseModel
from classes.storages.path_map import path_map


class LocalStorageOptions(StorageOptionsBaseModel):
    model_description = _("Local filesystem")
    path: str = Field(
        ...,
        title=_("Path"),
        description=_("Directory path on the host (in Docker it must be mounted into the container)")
    )


class PathStorageDriver(BaseStorageDriver):
    """Хранилище, доступное как каталог локальной ФС (local / NFS)."""
    capabilities = {'stream', 'backup'}
    options_model = LocalStorageOptions

    @property
    def path(self) -> str:
        return path_map.resolve(self.options.path)

    def _full_path(self, rel_path: str | None = None) -> str:
        if not rel_path:
            return self.path
        return os.path.join(self.path, str(rel_path).lstrip('/\\'))

    def check(self) -> tuple[bool, str | None]:
        path = self.path
        if not os.path.isdir(path):
            return False, f"Path not found: {path}"
        if not os.access(path, os.W_OK):
            return False, f"Path is not writable: {path}"
        return True, None

    def usage(self) -> dict | None:
        try:
            usage = psutil.disk_usage(self.path)
            return {
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": round(usage.percent, 2),
                "used_total": round(usage.percent, 2),
            }
        except Exception:
            return None

    def local_path(self) -> str:
        return self.path

    def exists(self, rel_path: str) -> bool:
        return os.path.exists(self._full_path(rel_path))

    def read_bytes(self, rel_path: str) -> bytes | None:
        full_path = self._full_path(rel_path)
        if not os.path.isfile(full_path):
            return None
        with open(full_path, 'rb') as f:
            return f.read()

    def write_bytes(self, rel_path: str, data: bytes) -> bool:
        full_path = self._full_path(rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, 'wb') as f:
            f.write(data)
        return True

    def delete(self, rel_path: str) -> bool:
        full_path = self._full_path(rel_path)
        if os.path.isfile(full_path):
            os.remove(full_path)
            return True
        return False

    def write_stream(self, rel_path: str, chunks) -> bool:
        full_path = self._full_path(rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        tmp_path = f"{full_path}.part"
        try:
            with open(tmp_path, 'wb') as f:
                for chunk in chunks:
                    if chunk:
                        f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, full_path)
            return True
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            raise

    def read_stream(self, rel_path: str, offset: int = 0, length: int | None = None):
        full_path = self._full_path(rel_path)

        def iterator():
            remaining = length
            with open(full_path, 'rb') as f:
                if offset:
                    f.seek(offset)
                while True:
                    size = 1024 * 1024
                    if remaining is not None:
                        if remaining <= 0:
                            break
                        size = min(size, remaining)
                    chunk = f.read(size)
                    if not chunk:
                        break
                    if remaining is not None:
                        remaining -= len(chunk)
                    yield chunk

        if not os.path.isfile(full_path):
            return None
        return iterator()

    def stat_size(self, rel_path: str) -> int | None:
        full_path = self._full_path(rel_path)
        if os.path.isfile(full_path):
            return os.path.getsize(full_path)
        return None

    def cleanup_incomplete(self) -> int:
        root = self._full_path('backups')
        removed = 0
        if not os.path.isdir(root):
            return 0
        for dirpath, _dirnames, filenames in os.walk(root):
            for filename in filenames:
                if filename.endswith('.part'):
                    try:
                        os.remove(os.path.join(dirpath, filename))
                        removed += 1
                    except Exception:
                        pass
        return removed


class LocalStorageDriver(PathStorageDriver):
    type = 'local'
    name = 'Local'
    description = _("Local disk or mounted directory")
