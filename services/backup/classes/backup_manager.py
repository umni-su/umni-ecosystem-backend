#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

import hashlib
import os
import queue
import threading
import time
from datetime import datetime, timedelta
from typing import Iterator

from sqlalchemy import text

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from database.session import read_session
from entities.backup import BackupEntity
from entities.enums.backup_enums import BackupStatus, BackupTrigger
from models.backup_model import BackupCreateModel, BackupModel
from models.enums.log_code import LogCode
from models.log_model import LogEntityCode
from repositories.backup_repository import BackupRepository
from services.backup.classes import archive
from services.backup.classes.components import (
    collect_files,
    normalize_selection,
    selected_tables,
    get_all_tables,
    FileEntry
)
from services.backup.classes.database import (
    dump_stream,
    restore_psql,
    terminate_connections,
    partial_restore_prefix
)
from services.backup.classes.errors import BackupCancelled


def _file_chunks(path: str, cancel_event=None) -> Iterator[bytes]:
    with open(path, 'rb') as f:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise BackupCancelled('Cancelled by user')
            chunk = f.read(64 * 1024)
            if not chunk:
                break
            yield chunk


class _ProgressReporter:
    def __init__(self, backup_id: int, existing_stats: dict | None = None):
        self.backup_id = backup_id
        self.existing_stats = dict(existing_stats or {})
        self.lock = threading.RLock()
        self.last_write = 0.0
        self.data = {
            'phase': 'collecting',
            'files_total': 0,
            'files_done': 0,
            'bytes_total': 0,
            'bytes_done': 0,
            'database': None,
        }

    def _calc(self, data: dict) -> dict:
        result = dict(data)
        phase = result.get('phase')
        if phase == 'done':
            percent = 100
        elif phase == 'collecting':
            percent = None
        elif phase == 'finalizing':
            percent = 99
        elif result.get('files_total', 0) > 0:
            if result.get('bytes_total', 0) > 0:
                percent = int(result.get('bytes_done', 0) * 100 / result['bytes_total'])
            else:
                percent = int(result.get('files_done', 0) * 100 / result['files_total'])
            percent = max(0, min(99, percent))
        else:
            percent = None
        result['percent'] = percent
        return result

    def snapshot(self) -> dict:
        with self.lock:
            return self._calc(self.data)

    def _should_write(self, force: bool) -> bool:
        now = time.time()
        if force or now - self.last_write >= 0.7:
            self.last_write = now
            return True
        return False

    def update(self, force: bool = False, **fields):
        with self.lock:
            self.data.update(fields)
            snapshot = self._calc(self.data)
            write = self._should_write(force)
        if write:
            BackupRepository.update_progress(self.backup_id, snapshot)

    def add_bytes(self, count: int):
        with self.lock:
            self.data['bytes_done'] = self.data.get('bytes_done', 0) + count
            snapshot = self._calc(self.data)
            write = self._should_write(False)
        if write:
            BackupRepository.update_progress(self.backup_id, snapshot)

    def file_done(self):
        with self.lock:
            self.data['files_done'] = self.data.get('files_done', 0) + 1
            snapshot = self._calc(self.data)
            write = self._should_write(False)
        if write:
            BackupRepository.update_progress(self.backup_id, snapshot)


def _alembic_revision() -> str | None:
    try:
        with read_session() as sess:
            row = sess.exec(text('SELECT version_num FROM alembic_version')).first()
            return row[0] if row else None
    except Exception:
        return None


class BackupManager:
    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._job_lock = threading.Lock()
        self._queue: queue.Queue[int] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._worker_lock = threading.Lock()
        self._current_backup_id: int | None = None
        self._cancel_events: dict[int, threading.Event] = {}
        self._cancel_lock = threading.Lock()

    def start(self):
        with self._worker_lock:
            if self._worker and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._worker_loop, daemon=True, name='backup-worker')
            self._worker.start()

    def wait_idle(self):
        self.start()

    @property
    def is_busy(self) -> bool:
        return self._job_lock.locked()

    @property
    def worker_alive(self) -> bool:
        with self._worker_lock:
            return bool(self._worker and self._worker.is_alive())

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def current_backup_id(self) -> int | None:
        return self._current_backup_id

    def enqueue(self, model: BackupCreateModel, trigger: str = BackupTrigger.MANUAL.value) -> BackupModel:
        if model.schedule_id is not None:
            schedule = BackupRepository.get_schedule(model.schedule_id)
            if schedule:
                model.preset = schedule.preset
                model.selection = schedule.selection
                model.storage_id = schedule.storage_id
                model.compression_level = schedule.compression_level
        preset, selection = normalize_selection(model.preset, model.selection)
        model.preset = preset
        model.selection = selection
        storage, _driver = BackupRepository.check_storage_usable(model.storage_id)
        backup = BackupRepository.create_backup(model, trigger)
        with self._cancel_lock:
            self._cancel_events[backup.id] = threading.Event()
        self.start()
        self._queue.put(backup.id)
        Logger.info(
            f"Backup #{backup.id} queued ({preset}) to storage '{storage.name}'",
            LoggerType.BACKUP
        )
        return backup

    def _worker_loop(self):
        while True:
            backup_id = self._queue.get()
            with self._job_lock:
                self._current_backup_id = backup_id
                try:
                    self._run_backup(backup_id)
                except Exception as e:
                    Logger.err(f"Backup #{backup_id} worker error: {e}", LoggerType.BACKUP)
                    try:
                        BackupRepository.update_backup(
                            backup_id,
                            status=BackupStatus.FAILED.value,
                            error=str(e),
                            finished_at=datetime.now(),
                        )
                    except Exception:
                        pass
                finally:
                    self._current_backup_id = None
                    with self._cancel_lock:
                        self._cancel_events.pop(backup_id, None)
            self._queue.task_done()

    def cancel_backup(self, backup_id: int) -> BackupModel | None:
        backup = BackupRepository.get_backup(backup_id)
        if backup is None:
            return None
        if backup.status not in (BackupStatus.PENDING.value, BackupStatus.RUNNING.value):
            raise ValueError('Backup is not active')
        with self._cancel_lock:
            event = self._cancel_events.get(backup_id)
            if event is None:
                event = threading.Event()
                self._cancel_events[backup_id] = event
            event.set()
        if backup.status == BackupStatus.PENDING.value and self._current_backup_id != backup_id:
            now = datetime.now()
            updated = BackupRepository.update_backup(
                backup_id,
                status=BackupStatus.CANCELLED.value,
                error='Cancelled by user',
                finished_at=now,
                duration_ms=0,
            )
            Logger.info(
                f"Backup #{backup_id} cancelled",
                LoggerType.BACKUP,
                with_db=True,
                entity_code=LogEntityCode(id=backup_id, code=LogCode.BACKUP_CANCELLED),
            )
            return updated
        return BackupRepository.get_backup(backup_id)

    def _run_backup(self, backup_id: int):
        backup = BackupRepository.get_backup(backup_id)
        if backup is None:
            return
        with self._cancel_lock:
            cancel_event = self._cancel_events.get(backup_id)
            if cancel_event is None:
                cancel_event = threading.Event()
                self._cancel_events[backup_id] = cancel_event
        if cancel_event.is_set():
            if backup.status != BackupStatus.CANCELLED.value:
                BackupRepository.update_backup(
                    backup_id,
                    status=BackupStatus.CANCELLED.value,
                    error='Cancelled by user',
                    finished_at=datetime.now(),
                    duration_ms=0,
                )
                Logger.info(
                    f"Backup #{backup_id} cancelled",
                    LoggerType.BACKUP,
                    with_db=True,
                    entity_code=LogEntityCode(id=backup_id, code=LogCode.BACKUP_CANCELLED),
                )
            return
        started = datetime.now()
        BackupRepository.update_backup(
            backup_id,
            status=BackupStatus.RUNNING.value,
            started_at=started,
            error=None,
        )
        log_code = LogEntityCode(id=backup_id, code=LogCode.BACKUP_STARTED)
        Logger.info(f"Backup #{backup_id} started", LoggerType.BACKUP,
                    with_db=True, entity_code=log_code)
        t0 = time.time()
        driver = None
        rel_path = None
        reporter = _ProgressReporter(backup_id, backup.stats)
        reporter.update(phase='collecting', force=True)
        try:
            storage, driver = BackupRepository.check_storage_usable(backup.storage_id)
            preset, selection = normalize_selection(backup.preset, backup.selection)
            exclude_roots: list[str] = []
            try:
                local_root = driver.local_path()
                if local_root:
                    exclude_roots.append(local_root)
            except Exception:
                pass
            files = collect_files(selection, exclude_roots, cancel_event)
            tables = selected_tables(preset, selection)
            has_data = any(flags.get('data') for flags in selection.values())
            full_dump = preset == 'full'
            reporter.update(
                phase='dumping' if has_data else ('files' if files else 'finalizing'),
                files_total=len(files),
                files_done=0,
                bytes_total=sum(f.size for f in files),
                bytes_done=0,
                database='pending' if has_data else None,
                force=True,
            )
            created = datetime.now()
            rel_path = f"backups/{created:%Y}/{created:%m}/{backup_id}-{created:%Y%m%d-%H%M%S}.bck.zst"

            manifest = {
                'format_version': 1,
                'backup_id': backup_id,
                'created_at': created.isoformat(),
                'app_name': 'umni-ecosystem',
                'alembic_revision': _alembic_revision(),
                'preset': preset,
                'selection': selection,
                'tables': tables if has_data else [],
                'database_mode': ('full' if full_dump else 'data') if has_data else None,
                'files': [
                    {
                        'name': f.name,
                        'component': f.component,
                        'target': f.target,
                        'size': f.size,
                    }
                    for f in files
                ],
            }

            def build(encoder: archive.ArchiveEncoder):
                encoder.manifest(manifest)
                if has_data:
                    reporter.update(phase='dumping', database='running', force=True)

                    def db_payload():
                        for chunk in dump_stream(full_dump, tables, cancel_event):
                            yield chunk
                        reporter.update(
                            phase='files' if files else 'finalizing',
                            database='done',
                            force=True,
                        )

                    encoder.database(db_payload(), full_dump)
                elif files:
                    reporter.update(phase='files', force=True)
                for entry in files:
                    try:
                        source = open(entry.target, 'rb')
                    except FileNotFoundError:
                        Logger.warn(
                            f"Backup #{backup_id}: file '{entry.target}' not found, skipping",
                            LoggerType.BACKUP,
                        )
                        reporter.add_bytes(entry.size)
                        reporter.file_done()
                        continue

                    def file_payload(entry=entry, source=source):
                        try:
                            while True:
                                if cancel_event.is_set():
                                    raise BackupCancelled('Cancelled by user')
                                chunk = source.read(64 * 1024)
                                if not chunk:
                                    break
                                reporter.add_bytes(len(chunk))
                                yield chunk
                        finally:
                            try:
                                source.close()
                            except Exception:
                                pass
                        reporter.file_done()

                    try:
                        encoder.file(
                            entry.name,
                            entry.component,
                            entry.target,
                            entry.size,
                            file_payload(),
                        )
                    finally:
                        try:
                            source.close()
                        except Exception:
                            pass
                reporter.update(phase='finalizing', force=True)

            compression_level = 3
            if isinstance(backup.stats, dict):
                try:
                    compression_level = max(1, min(19, int(backup.stats.get('compression_level', 3))))
                except Exception:
                    compression_level = 3
            size, sha = archive.write_archive(
                driver,
                rel_path,
                build,
                compression_level=compression_level,
                cancel_event=cancel_event
            )
            finished = datetime.now()
            reporter.update(
                phase='done',
                database='done' if has_data else None,
                files_done=len(files),
                bytes_done=sum(f.size for f in files),
                force=True,
            )
            stats = {
                'compression_level': compression_level,
                'files': len(files),
                'file_bytes': sum(f.size for f in files),
                'tables': len(tables) if has_data else 0,
                'progress': reporter.snapshot(),
            }
            BackupRepository.update_backup(
                backup_id,
                status=BackupStatus.SUCCESS.value,
                address=rel_path,
                size_bytes=size,
                checksum_sha256=sha,
                finished_at=finished,
                duration_ms=int((time.time() - t0) * 1000),
                stats=stats,
            )
            log_code = LogEntityCode(id=backup_id, code=LogCode.BACKUP_COMPLETED)
            Logger.info(
                f"Backup #{backup_id} completed: {size} bytes, {len(files)} files",
                LoggerType.BACKUP,
                with_db=True,
                entity_code=log_code,
                details={'address': rel_path, 'size': size, 'storage_id': backup.storage_id}
            )
            if backup.schedule_id is not None:
                self.apply_retention(backup.schedule_id)
        except BackupCancelled:
            if driver is not None and rel_path:
                try:
                    if driver.exists(rel_path):
                        driver.delete(rel_path)
                except Exception:
                    pass
            finished = datetime.now()
            reporter.update(phase='cancelled', force=True)
            stats = dict(backup.stats or {})
            stats['progress'] = reporter.snapshot()
            BackupRepository.update_backup(
                backup_id,
                status=BackupStatus.CANCELLED.value,
                error='Cancelled by user',
                finished_at=finished,
                duration_ms=int((time.time() - t0) * 1000),
                stats=stats,
            )
            Logger.info(
                f"Backup #{backup_id} cancelled",
                LoggerType.BACKUP,
                with_db=True,
                entity_code=LogEntityCode(id=backup_id, code=LogCode.BACKUP_CANCELLED),
            )
        except Exception as e:
            if driver is not None and rel_path:
                try:
                    if driver.exists(rel_path):
                        driver.delete(rel_path)
                except Exception:
                    pass
            finished = datetime.now()
            reporter.update(phase='failed', force=True)
            BackupRepository.update_backup(
                backup_id,
                status=BackupStatus.FAILED.value,
                error=str(e),
                finished_at=finished,
                duration_ms=int((time.time() - t0) * 1000),
            )
            log_code = LogEntityCode(id=backup_id, code=LogCode.BACKUP_FAILED)
            Logger.err(
                f"Backup #{backup_id} failed: {e}",
                LoggerType.BACKUP,
                with_db=True,
                entity_code=log_code,
            )

    def delete_backup(self, backup_id: int, remove_file: bool = True):
        backup = BackupRepository.get_backup(backup_id)
        if backup is None:
            return False
        if backup.status in (BackupStatus.RUNNING.value, BackupStatus.PENDING.value):
            raise ValueError('Backup is active; cancel it first')
        if remove_file and backup.address:
            try:
                storage, driver = BackupRepository.check_storage_usable(backup.storage_id)
                driver.delete(backup.address)
            except Exception as e:
                Logger.warn(f"Failed to delete backup file #{backup_id}: {e}", LoggerType.BACKUP)
        BackupRepository.delete_backup(backup_id)
        Logger.info(
            f"Backup #{backup_id} deleted",
            LoggerType.BACKUP,
            with_db=True,
            entity_code=LogEntityCode(id=backup_id, code=LogCode.BACKUP_DELETED),
        )
        return True

    def apply_retention(self, schedule_id: int):
        schedule = BackupRepository.get_schedule(schedule_id)
        if schedule is None:
            return
        keep = schedule.retention_keep if schedule.retention_keep is not None else 0
        days = schedule.retention_days if schedule.retention_days is not None else 0
        if keep <= 0 and days <= 0:
            return

        with read_session() as sess:
            rows = sess.query(BackupEntity).filter(
                BackupEntity.schedule_id == schedule_id,
                BackupEntity.status == BackupStatus.SUCCESS.value,
            ).order_by(BackupEntity.id.desc()).all()
        cutoff = datetime.now() - timedelta(days=days) if days > 0 else None
        for idx, row in enumerate(rows):
            keep_by_count = keep > 0 and idx < keep
            keep_by_days = cutoff is None or (row.created is not None and row.created >= cutoff)
            if keep_by_count and keep_by_days:
                continue
            if keep <= 0 and cutoff is None:
                continue
            if keep_by_count and cutoff is not None and not keep_by_days:
                should_delete = True
            elif not keep_by_count:
                should_delete = True
            else:
                should_delete = False
            if should_delete:
                try:
                    self.delete_backup(row.id)
                except Exception as e:
                    Logger.err(f"Retention delete #{row.id} failed: {e}", LoggerType.BACKUP)

    def restore(self, backup_id: int, selection_override: dict | None = None) -> dict:
        if not self._job_lock.acquire(blocking=False):
            raise ValueError('Another backup or restore is in progress')
        try:
            return self._restore_locked(backup_id, selection_override)
        finally:
            self._job_lock.release()

    def _restore_locked(self, backup_id: int, selection_override: dict | None) -> dict:
        backup = BackupRepository.get_backup(backup_id)
        if backup is None:
            raise ValueError('Backup not found')
        if backup.status != BackupStatus.SUCCESS.value or not backup.address:
            raise ValueError('Backup is not available for restore')
        storage, driver = BackupRepository.check_storage_usable(backup.storage_id)
        preset, backup_selection = normalize_selection(backup.preset, backup.selection)
        if selection_override is not None:
            _, restore_selection = normalize_selection('custom', selection_override)
            for comp_id, flags in restore_selection.items():
                if comp_id not in backup_selection:
                    raise ValueError(f"Component '{comp_id}' is not present in backup")
                if flags.get('data') and not backup_selection[comp_id].get('data'):
                    raise ValueError(f"Component '{comp_id}' has no data in backup")
                if flags.get('files') and not backup_selection[comp_id].get('files'):
                    raise ValueError(f"Component '{comp_id}' has no files in backup")
            backup_has_data = any(flags.get('data') for flags in backup_selection.values())
            override_has_data = any(flags.get('data') for flags in restore_selection.values())
            if backup_has_data and not override_has_data:
                # restoring only selected files from a backup that contains database
                restore_db = False
            elif backup_has_data and override_has_data:
                backup_data_comps = {k for k, v in backup_selection.items() if v.get('data')}
                override_data_comps = {k for k, v in restore_selection.items() if v.get('data')}
                if not backup_data_comps.issubset(override_data_comps):
                    raise ValueError(
                        'Partial database restore is not supported: select all data components '
                        'or restore only files'
                    )
                restore_db = True
            else:
                restore_db = False
            restore_files_selection = restore_selection
        else:
            restore_db = any(flags.get('data') for flags in backup_selection.values())
            restore_files_selection = backup_selection

        LogCodeStart = LogEntityCode(id=backup_id, code=LogCode.RESTORE_STARTED)
        Logger.info(f"Restore of backup #{backup_id} started", LoggerType.BACKUP,
                    with_db=True, entity_code=LogCodeStart)
        t0 = time.time()
        stream = driver.read_stream(backup.address)
        if stream is None:
            raise ValueError('Backup file not found in storage')
        hasher = hashlib.sha256()

        def hashed_chunks():
            for chunk in stream:
                hasher.update(chunk)
                yield chunk

        reader = archive.ArchiveReader(hashed_chunks())
        manifest = None
        restored_files = 0
        restored_db = False
        try:
            while True:
                header = reader.next_header()
                if header is None:
                    break
                htype = header.get('type')
                if htype == 'manifest':
                    import json
                    payload = b''.join(reader.payload())
                    manifest = json.loads(payload.decode('utf-8'))
                    if manifest.get('format_version') != 1:
                        raise ValueError('Unsupported backup format version')
                elif htype == 'database':
                    if not restore_db:
                        for _ in reader.payload():
                            pass
                        continue
                    from database.engine import engine
                    terminate_connections()
                    try:
                        engine.dispose()
                    except Exception:
                        pass
                    mode = header.get('mode')
                    tables = (manifest or {}).get('tables') or get_all_tables()
                    prefix = None if mode == 'full' else partial_restore_prefix(tables)
                    restore_psql(reader.payload(), prefix=prefix)
                    restored_db = True
                    try:
                        engine.dispose()
                    except Exception:
                        pass
                elif htype == 'file':
                    component = header.get('component')
                    selected = False
                    if component in restore_files_selection:
                        selected = bool(restore_files_selection[component].get('files'))
                    if not selected:
                        for _ in reader.payload():
                            pass
                        continue
                    target = header.get('target')
                    if not target or '..' in os.path.normpath(target).split(os.sep):
                        raise ValueError('Invalid file target in backup')
                    payload = reader.payload()
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    tmp_target = f'{target}.restore-part'
                    try:
                        with open(tmp_target, 'wb') as f:
                            for chunk in payload:
                                f.write(chunk)
                        os.replace(tmp_target, target)
                    except Exception:
                        try:
                            if os.path.exists(tmp_target):
                                os.remove(tmp_target)
                        except Exception:
                            pass
                        raise
                    restored_files += 1
                else:
                    for _ in reader.payload():
                        pass
            try:
                reader.finish()
            except Exception:
                pass
            try:
                for _ in hashed_chunks():
                    pass
            except Exception:
                pass
            if backup.checksum_sha256 and hasher.hexdigest() != backup.checksum_sha256:
                raise ValueError('Backup checksum mismatch')
        except Exception as e:
            Logger.err(
                f"Restore of backup #{backup_id} failed: {e}",
                LoggerType.BACKUP,
                with_db=True,
                entity_code=LogEntityCode(id=backup_id, code=LogCode.RESTORE_FAILED),
            )
            raise
        result = {
            'backup_id': backup_id,
            'restored_database': restored_db,
            'restored_files': restored_files,
            'duration_ms': int((time.time() - t0) * 1000),
        }
        Logger.info(
            f"Restore of backup #{backup_id} completed",
            LoggerType.BACKUP,
            with_db=True,
            entity_code=LogEntityCode(id=backup_id, code=LogCode.RESTORE_COMPLETED),
            details=result,
        )
        return result


backup_manager = BackupManager()
