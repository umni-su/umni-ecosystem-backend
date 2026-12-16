#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

import hashlib
import io
import json
import queue
import struct
import threading
from typing import Callable, Iterator

import zstandard

from services.backup.classes.errors import BackupCancelled


MAGIC = b'UMNIBACKUP1\n'
FRAME_HEADER = struct.Struct('<I')


class ArchiveEncoder:
    def __init__(self, out):
        self.out = out
        self.out.write(MAGIC)

    def _write_header(self, header: dict):
        self.out.write(json.dumps(header, ensure_ascii=False).encode('utf-8') + b'\n')

    def write_entry(self, header: dict, payload: Iterator[bytes] | bytes | None = None):
        self._write_header(header)
        if payload is None:
            self.out.write(FRAME_HEADER.pack(0))
            return
        if isinstance(payload, (bytes, bytearray)):
            payload = iter([bytes(payload)])
        for chunk in payload:
            if not chunk:
                continue
            data = bytes(chunk)
            self.out.write(FRAME_HEADER.pack(len(data)))
            self.out.write(data)
        self.out.write(FRAME_HEADER.pack(0))

    def finish(self):
        self.write_entry({'type': 'end'})

    def manifest(self, manifest: dict):
        payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
        self.write_entry({'type': 'manifest', 'name': 'manifest.json'}, payload)

    def database(self, payload: Iterator[bytes], full: bool):
        self.write_entry(
            {'type': 'database', 'name': 'database/dump.sql', 'mode': 'full' if full else 'data'},
            payload
        )

    def file(self, name: str, component: str, target: str, size: int, payload: Iterator[bytes]):
        self.write_entry(
            {
                'type': 'file',
                'name': name,
                'component': component,
                'target': target,
                'size': size,
            },
            payload
        )


class _QueueFile(io.RawIOBase):
    def __init__(self, q: queue.Queue, stop: threading.Event, cancel_event: threading.Event | None = None):
        self.q = q
        self.stop = stop
        self.cancel_event = cancel_event

    def writable(self):
        return True

    def write(self, data):
        if self.stop.is_set():
            raise InterruptedError('Archive write cancelled')
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise BackupCancelled('Cancelled by user')
        data = bytes(data)
        if data:
            self.q.put(data)
        return len(data)

    def flush(self):
        return


def write_archive(driver, rel_path: str, build: Callable[[ArchiveEncoder], None],
                  compression_level: int = 3, cancel_event: threading.Event | None = None) -> tuple[int, str]:
    """Потоково пишет архив в драйвер хранилища. Возвращает (size, sha256)."""
    q: queue.Queue = queue.Queue(maxsize=32)
    stop = threading.Event()
    errors: list[Exception] = []

    def producer():
        try:
            sink = _QueueFile(q, stop, cancel_event)
            cctx = zstandard.ZstdCompressor(level=compression_level).stream_writer(sink, closefd=False)
            encoder = ArchiveEncoder(cctx)
            build(encoder)
            encoder.finish()
            cctx.flush()
            try:
                cctx.close()
            except Exception:
                pass
        except Exception as e:
            errors.append(e)
            stop.set()
        finally:
            try:
                q.put(None, timeout=0.5)
            except queue.Full:
                pass

    thread = threading.Thread(target=producer, daemon=True)
    thread.start()

    hasher = hashlib.sha256()
    size = 0

    def chunks():
        nonlocal size
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise BackupCancelled('Cancelled by user')
            if stop.is_set() and errors:
                raise errors[0]
            try:
                item = q.get(timeout=0.2)
            except queue.Empty:
                if stop.is_set():
                    if errors:
                        raise errors[0]
                    break
                continue
            if item is None:
                if errors:
                    raise errors[0]
                break
            if cancel_event is not None and cancel_event.is_set():
                raise BackupCancelled('Cancelled by user')
            if stop.is_set() and errors:
                raise errors[0]
            size += len(item)
            hasher.update(item)
            yield item

    try:
        driver.write_stream(rel_path, chunks())
    except Exception:
        stop.set()
        raise
    finally:
        thread.join(timeout=5)
    if cancel_event is not None and cancel_event.is_set():
        raise BackupCancelled('Cancelled by user')
    if errors:
        raise errors[0]
    return size, hasher.hexdigest()


class _ChunkFile(io.RawIOBase):
    def __init__(self, chunks):
        self._iter = iter(chunks)
        self._buf = bytearray()
        self._eof = False

    def readable(self):
        return True

    def _pull(self):
        if self._eof:
            return False
        try:
            chunk = next(self._iter)
            if chunk:
                self._buf.extend(chunk)
            return True
        except StopIteration:
            self._eof = True
            return False

    def read(self, size=-1):
        if size is None or size < 0:
            while self._pull():
                pass
            data = bytes(self._buf)
            self._buf.clear()
            return data
        while len(self._buf) < size and not self._eof:
            if not self._pull():
                break
        data = bytes(self._buf[:size])
        del self._buf[:size]
        return data


class ArchiveReader:
    def __init__(self, chunks: Iterator[bytes]):
        self._file = _ChunkFile(chunks)
        self._stream = zstandard.ZstdDecompressor().stream_reader(self._file)
        magic = self._read_exact(len(MAGIC))
        if magic != MAGIC:
            raise ValueError('Invalid backup archive')
        self._payload_open = False
        self._ended = False

    def _read_exact(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            part = self._stream.read(n - len(out))
            if not part:
                if not out:
                    return bytes(out)
                raise EOFError('Unexpected end of backup archive')
            out.extend(part)
        return bytes(out)

    def _read_line(self) -> bytes:
        out = bytearray()
        while True:
            b = self._stream.read(1)
            if not b:
                raise EOFError('Unexpected end of backup archive header')
            out.extend(b)
            if b == b'\n':
                return bytes(out)

    def _drain_payload(self):
        if not self._payload_open:
            return
        while True:
            length_bytes = self._read_exact(4)
            if len(length_bytes) < 4:
                self._payload_open = False
                return
            length = FRAME_HEADER.unpack(length_bytes)[0]
            if length == 0:
                self._payload_open = False
                return
            self._read_exact(length)

    def next_header(self) -> dict | None:
        self._drain_payload()
        line = self._read_line()
        header = json.loads(line.decode('utf-8'))
        if header.get('type') == 'end':
            self._ended = True
            return None
        self._payload_open = True
        return header

    def payload(self) -> Iterator[bytes]:
        if not self._payload_open:
            return
        while True:
            length_bytes = self._read_exact(4)
            if len(length_bytes) < 4:
                self._payload_open = False
                return
            length = FRAME_HEADER.unpack(length_bytes)[0]
            if length == 0:
                self._payload_open = False
                return
            yield self._read_exact(length)

    def finish(self):
        if self._ended:
            return
        self._drain_payload()
        while self.next_header() is not None:
            pass
