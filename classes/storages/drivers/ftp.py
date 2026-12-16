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

import ftplib
import io
import posixpath
from contextlib import contextmanager

from pydantic import Field

from classes.l10n.l10n import _
from classes.storages.base import BaseStorageDriver, StorageOptionsBaseModel


class FtpStorageOptions(StorageOptionsBaseModel):
    model_description = _("FTP server")
    host: str = Field(..., title=_("Host"), description=_("FTP host"))
    port: int = Field(default=21, title=_("Port"), description=_("FTP port"))
    username: str | None = Field(default=None, title=_("Username"), description=_("Username"))
    password: str | None = Field(
        default=None,
        title=_("Password"),
        json_schema_extra={"sensitive": True, "sensitive_type": "password"},
        description=_("Password")
    )
    tls: bool = Field(default=False, title=_("TLS"), description=_("Use FTPS (explicit TLS)"))
    base_path: str | None = Field(
        default='/',
        title=_("Base path"),
        description=_("Base directory on the server")
    )


class FtpStorageDriver(BaseStorageDriver):
    type = 'ftp'
    name = 'FTP'
    description = _("FTP/FTPS server (backup only)")
    capabilities = {'backup'}
    options_model = FtpStorageOptions

    @contextmanager
    def _connection(self):
        options: FtpStorageOptions = self.options
        conn = ftplib.FTP_TLS() if options.tls else ftplib.FTP()
        try:
            conn.connect(options.host, int(options.port or 21), timeout=5)
            conn.login(
                options.username or 'anonymous',
                options.get_decrypted('password') or ''
            )
            if options.tls:
                conn.prot_p()
            yield conn
        finally:
            try:
                conn.quit()
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass

    def _full_path(self, rel_path: str | None = None) -> str:
        base = (self.options.base_path or '/').strip()
        if not base:
            base = '/'
        path = str(rel_path or '').lstrip('/')
        if path:
            return posixpath.join(base, path)
        return base

    @staticmethod
    def _ensure_parent_dirs(conn: ftplib.FTP, full_path: str):
        parent = posixpath.dirname(full_path)
        if not parent or parent in ('/', '.'):
            return
        absolute = parent.startswith('/')
        current = ''
        for part in [p for p in parent.split('/') if p]:
            current = f"{current}/{part}" if absolute else (f"{current}/{part}" if current else part)
            try:
                conn.mkd(current)
            except ftplib.error_perm:
                pass

    def check(self) -> tuple[bool, str | None]:
        try:
            with self._connection() as conn:
                conn.pwd()
            return True, None
        except Exception as e:
            return False, str(e)

    def exists(self, rel_path: str) -> bool:
        try:
            with self._connection() as conn:
                try:
                    conn.size(self._full_path(rel_path))
                    return True
                except ftplib.error_perm:
                    name = posixpath.basename(str(rel_path))
                    parent = posixpath.dirname(self._full_path(rel_path))
                    try:
                        return name in conn.nlst(parent)
                    except Exception:
                        return False
        except Exception:
            return False

    def read_bytes(self, rel_path: str) -> bytes | None:
        buffer = io.BytesIO()
        try:
            with self._connection() as conn:
                conn.retrbinary(f"RETR {self._full_path(rel_path)}", buffer.write)
            return buffer.getvalue()
        except Exception:
            return None

    def write_bytes(self, rel_path: str, data: bytes) -> bool:
        full_path = self._full_path(rel_path)
        with self._connection() as conn:
            self._ensure_parent_dirs(conn, full_path)
            conn.storbinary(f"STOR {full_path}", io.BytesIO(data))
        return True

    def delete(self, rel_path: str) -> bool:
        try:
            with self._connection() as conn:
                conn.delete(self._full_path(rel_path))
            return True
        except Exception:
            return False

    def write_stream(self, rel_path: str, chunks) -> bool:
        full_path = self._full_path(rel_path)
        part_path = f"{full_path}.part"

        class IterReader(io.RawIOBase):
            def __init__(self, iterator):
                self._it = iter(iterator)
                self._buf = b''

            def readable(self):
                return True

            def read(self, size=-1):
                if size is None or size < 0:
                    size = 64 * 1024
                while len(self._buf) < size:
                    try:
                        self._buf += next(self._it)
                    except StopIteration:
                        break
                out, self._buf = self._buf[:size], self._buf[size:]
                return out

        with self._connection() as conn:
            self._ensure_parent_dirs(conn, full_path)
            try:
                conn.storbinary(f"STOR {part_path}", IterReader(chunks), blocksize=64 * 1024)
                try:
                    conn.rename(part_path, full_path)
                except Exception:
                    try:
                        conn.delete(full_path)
                    except Exception:
                        pass
                    conn.rename(part_path, full_path)
                return True
            except Exception:
                try:
                    conn.delete(part_path)
                except Exception:
                    pass
                raise

    def read_stream(self, rel_path: str, offset: int = 0, length: int | None = None):
        import queue as queue_module
        import threading

        full_path = self._full_path(rel_path)
        eof = object()
        q = queue_module.Queue(maxsize=8)
        errors = []

        def producer():
            try:
                with self._connection() as conn:
                    conn.retrbinary(
                        f"RETR {full_path}",
                        lambda data: q.put(data),
                        blocksize=64 * 1024,
                        rest=offset if offset else None,
                    )
            except Exception as e:
                errors.append(e)
            finally:
                q.put(eof)

        thread = threading.Thread(target=producer, daemon=True)
        thread.start()

        def iterator():
            remaining = length
            while True:
                item = q.get()
                if item is eof:
                    break
                if remaining is not None:
                    if len(item) > remaining:
                        item = item[:remaining]
                    remaining -= len(item)
                if item:
                    yield item
                if remaining is not None and remaining <= 0:
                    break
            if errors:
                raise errors[0]

        return iterator()

    def read_range(self, rel_path: str, offset: int, length: int) -> bytes | None:
        full_path = self._full_path(rel_path)
        buf = bytearray()

        class Enough(Exception):
            pass

        def callback(data):
            buf.extend(data)
            if len(buf) >= length:
                raise Enough()

        try:
            with self._connection() as conn:
                try:
                    conn.retrbinary(
                        f"RETR {full_path}",
                        callback,
                        blocksize=64 * 1024,
                        rest=offset if offset else None,
                    )
                except Enough:
                    pass
            return bytes(buf[:length])
        except Exception:
            return None

    def stat_size(self, rel_path: str) -> int | None:
        try:
            with self._connection() as conn:
                return int(conn.size(self._full_path(rel_path)))
        except Exception:
            return None

    def cleanup_incomplete(self) -> int:
        removed = 0
        base = self._full_path('backups')

        def walk(conn, path):
            nonlocal removed
            try:
                entries = list(conn.mlsd(path))
            except Exception:
                return
            for name, facts in entries:
                if name in ('.', '..'):
                    continue
                full = posixpath.join(path, name)
                if facts.get('type') == 'dir':
                    walk(conn, full)
                elif name.endswith('.part'):
                    try:
                        conn.delete(full)
                        removed += 1
                    except Exception:
                        pass

        try:
            with self._connection() as conn:
                walk(conn, base)
        except Exception:
            pass
        return removed
