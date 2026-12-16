#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

import glob
import os
import shutil
import subprocess
import threading
from typing import Iterator

import psycopg2
from sqlmodel import SQLModel

from config.settings import settings
from services.backup.classes.errors import BackupCancelled

_RESOLVED_BINARIES: dict[str, str] = {}


def resolve_pg_binary(configured: str, name: str) -> str:
    """Находит pg_dump/psql: явный путь, PATH, затем стандартные каталоги PostgreSQL."""
    if name in _RESOLVED_BINARIES:
        return _RESOLVED_BINARIES[name]
    candidates: list[str] = []
    if configured:
        candidates.append(configured)
        if os.path.dirname(configured) and not os.path.isfile(configured):
            pass
    if configured and not os.path.dirname(configured):
        found = shutil.which(configured)
        if found:
            candidates.insert(0, found)
    elif configured and os.path.isfile(configured):
        candidates.insert(0, configured)
    if os.name == 'nt':
        exe = f'{name}.exe'
        for root in (
            os.environ.get('PGHOME', ''),
            r'C:\Program Files\PostgreSQL',
            r'C:\Program Files (x86)\PostgreSQL',
        ):
            if not root:
                continue
            for pattern in (os.path.join(root, '*', 'bin', exe), os.path.join(root, 'bin', exe)):
                matches = sorted(glob.glob(pattern), reverse=True)
                candidates.extend(matches)
    if shutil.which(name):
        candidates.append(shutil.which(name))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            _RESOLVED_BINARIES[name] = candidate
            return candidate
    raise RuntimeError(
        f"{name} not found ('{configured}'). Install postgresql-client, "
        f"add it to PATH or set BACKUP_{'PG_DUMP' if name == 'pg_dump' else 'PSQL'}_PATH"
    )


def _pg_env() -> dict:
    env = os.environ.copy()
    env['PGPASSWORD'] = settings.DB_PASSWORD or ''
    env['PGCLIENTENCODING'] = 'UTF8'
    return env


def _connection_args() -> list[str]:
    return [
        '-h', str(settings.DB_HOST),
        '-p', str(settings.DB_PORT),
        '-U', str(settings.DB_USER),
    ]


def dump_command(full: bool, tables: list[str] | None = None) -> list[str]:
    cmd = [
        resolve_pg_binary(settings.BACKUP_PG_DUMP_PATH, 'pg_dump'),
        '--format=plain',
        '--encoding=UTF8',
        '--no-owner',
        '--no-privileges',
    ]
    if full:
        cmd.extend(['--clean', '--if-exists'])
    else:
        cmd.append('--data-only')
        for table in tables or []:
            cmd.append(f'--table=public.{table}')
    cmd.extend(_connection_args())
    cmd.append(str(settings.DB_NAME))
    return cmd


def dump_stream(full: bool, tables: list[str] | None = None, cancel_event=None) -> Iterator[bytes]:
    cmd = dump_command(full, tables)
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_pg_env(),
        )
    except FileNotFoundError as e:
        raise RuntimeError(f"pg_dump not found: {cmd[0]}") from e

    stderr_chunks: list[bytes] = []

    def read_stderr():
        try:
            for line in iter(proc.stderr.readline, b''):
                stderr_chunks.append(line)
        except Exception:
            pass

    err_thread = threading.Thread(target=read_stderr, daemon=True)
    err_thread.start()
    cancelled = False
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                try:
                    proc.kill()
                except Exception:
                    pass
                raise BackupCancelled('Cancelled by user')
            chunk = proc.stdout.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        err_thread.join(timeout=2)
        if cancelled:
            proc.wait(timeout=5)
        else:
            proc.wait()
    if cancelled:
        raise BackupCancelled('Cancelled by user')
    if proc.returncode != 0:
        error = b''.join(stderr_chunks).decode('utf-8', errors='replace').strip()
        raise RuntimeError(f"pg_dump failed: {error or proc.returncode}")


def terminate_connections():
    try:
        conn = psycopg2.connect(
            host=settings.DB_HOST,
            port=settings.DB_PORT,
            user=settings.DB_USER,
            password=settings.DB_PASSWORD,
            dbname=settings.DB_NAME,
        )
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (settings.DB_NAME,)
                )
        finally:
            conn.close()
    except Exception:
        pass


def partial_restore_prefix(tables: list[str]) -> str:
    selected = set(tables)
    ordered = [t.name for t in SQLModel.metadata.sorted_tables if t.name in selected]
    lines = ['SET client_min_messages = warning;']
    for table in reversed(ordered):
        lines.append(f'DELETE FROM public."{table}";')
    return '\n'.join(lines) + '\n'


def restore_psql(chunks: Iterator[bytes], prefix: str | None = None) -> int:
    cmd = [
        resolve_pg_binary(settings.BACKUP_PSQL_PATH, 'psql'),
        '-v', 'ON_ERROR_STOP=1',
        '--single-transaction',
        '-q',
        *_connection_args(),
        str(settings.DB_NAME),
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_pg_env(),
        )
    except FileNotFoundError as e:
        raise RuntimeError(f"psql not found: {cmd[0]}") from e

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    def reader(stream, target):
        try:
            for line in iter(stream.readline, b''):
                target.append(line)
        except Exception:
            pass

    out_thread = threading.Thread(target=reader, args=(proc.stdout, stdout_chunks), daemon=True)
    err_thread = threading.Thread(target=reader, args=(proc.stderr, stderr_chunks), daemon=True)
    out_thread.start()
    err_thread.start()

    written = 0
    try:
        if prefix:
            proc.stdin.write(prefix.encode('utf-8'))
            proc.stdin.flush()
        for chunk in chunks:
            if chunk:
                proc.stdin.write(chunk)
                written += len(chunk)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    finally:
        out_thread.join(timeout=5)
        err_thread.join(timeout=5)
        proc.wait()

    if proc.returncode != 0:
        error = b''.join(stderr_chunks).decode('utf-8', errors='replace').strip()
        raise RuntimeError(f"psql restore failed: {error or proc.returncode}")
    return written
