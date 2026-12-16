#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from classes.auth.auth import Auth
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from config.settings import settings
from models.backup_model import (
    BackupComponentModel,
    BackupCreateModel,
    BackupModel,
    BackupRestoreModel,
    BackupScheduleBaseModel,
    BackupScheduleModel
)
from models.pagination_model import PaginatedResponse
from repositories.backup_repository import BackupRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut
from services.backup.backup_service import register_schedule_task, remove_schedule_task
from services.backup.classes.backup_manager import backup_manager
from services.backup.classes.components import (
    list_components,
    normalize_selection
)
from services.scheduler.enums.schedule_frequency import ScheduleFrequency

backups = APIRouter(
    prefix='/backups',
    tags=['backups']
)


@backups.get('/components', response_model=list[BackupComponentModel])
def get_backup_components(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return list_components()


@backups.get('/schedules', response_model=list[BackupScheduleModel])
def get_backup_schedules(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return BackupRepository.list_schedules()


def _validate_schedule(model: BackupScheduleBaseModel):
    try:
        model.preset, model.selection = normalize_selection(model.preset, model.selection)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        ScheduleFrequency(model.frequency.upper())
        model.frequency = model.frequency.upper()
    except ValueError:
        raise HTTPException(status_code=400, detail='Invalid schedule frequency')
    model.interval = max(1, int(model.interval or 1))
    if model.compression_level < 1 or model.compression_level > 19:
        raise HTTPException(status_code=400, detail='Compression level must be 1..19')


@backups.post('/schedules', response_model=BackupScheduleModel)
def create_backup_schedule(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        model: BackupScheduleBaseModel,
):
    _validate_schedule(model)
    schedule = BackupRepository.create_schedule(model)
    register_schedule_task(schedule)
    return schedule


@backups.put('/schedules/{schedule_id}', response_model=BackupScheduleModel)
def update_backup_schedule(
        schedule_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        model: BackupScheduleBaseModel,
):
    _validate_schedule(model)
    schedule = BackupRepository.update_schedule(schedule_id, model)
    if schedule is None:
        raise HTTPException(status_code=404, detail='Schedule not found')
    register_schedule_task(schedule)
    return schedule


@backups.delete('/schedules/{schedule_id}', response_model=SuccessResponse)
def delete_backup_schedule(
        schedule_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    remove_schedule_task(schedule_id)
    success = BackupRepository.delete_schedule(schedule_id)
    if not success:
        raise HTTPException(status_code=404, detail='Schedule not found')
    return SuccessResponse(success=True)


@backups.post('', response_model=BackupModel)
def create_backup(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        model: BackupCreateModel,
):
    try:
        return backup_manager.enqueue(model, trigger='manual')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Failed to queue backup: {e}", LoggerType.BACKUP)
        raise HTTPException(status_code=500, detail=str(e))


@backups.get('', response_model=PaginatedResponse[BackupModel])
def get_backups(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        page: int = Query(default=1, ge=1),
        size: int = Query(default=20, ge=1, le=200),
):
    from models.pagination_model import PageParams
    return BackupRepository.list_backups(PageParams(page=page, size=size))


@backups.get('/{backup_id}', response_model=BackupModel)
def get_backup(
        backup_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    backup = BackupRepository.get_backup(backup_id)
    if backup is None:
        raise HTTPException(status_code=404, detail='Backup not found')
    return backup


@backups.delete('/{backup_id}', response_model=SuccessResponse)
def delete_backup(
        backup_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        remove_file: bool = Query(default=True),
):
    try:
        success = backup_manager.delete_backup(backup_id, remove_file=remove_file)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not success:
        raise HTTPException(status_code=404, detail='Backup not found')
    return SuccessResponse(success=True)


def _parse_range(range_header: str | None, size: int) -> tuple[int, int] | None:
    if not range_header:
        return None
    if not range_header.startswith('bytes='):
        raise HTTPException(status_code=416, detail='Invalid range')
    spec = range_header[6:].split(',')[0].strip()
    if '-' not in spec:
        raise HTTPException(status_code=416, detail='Invalid range')
    start_s, end_s = spec.split('-', 1)
    try:
        if start_s == '':
            length = int(end_s)
            start = max(0, size - length)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1
    except ValueError:
        raise HTTPException(status_code=416, detail='Invalid range')
    if start < 0 or start >= size or end < start:
        raise HTTPException(status_code=416, detail='Range not satisfiable')
    end = min(end, size - 1)
    return start, end


@backups.api_route('/{backup_id}/download', methods=['GET', 'HEAD'])
def download_backup(
        backup_id: int,
        request: Request,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        offset: int | None = Query(default=None, ge=0),
        limit: int | None = Query(default=None, ge=1),
):
    backup = BackupRepository.get_backup(backup_id)
    if backup is None:
        raise HTTPException(status_code=404, detail='Backup not found')
    if backup.status != 'success' or not backup.address:
        raise HTTPException(status_code=409, detail='Backup is not available')
    try:
        storage, driver = BackupRepository.check_storage_usable(backup.storage_id)
    except HTTPException:
        raise
    size = backup.size_bytes or driver.stat_size(backup.address)
    if size is None:
        raise HTTPException(status_code=404, detail='Backup file not found')

    range_pair = _parse_range(request.headers.get('range'), size)
    if offset is not None or limit is not None:
        start = offset or 0
        length = limit or max(1, int(settings.BACKUP_CHUNK_SIZE))
        if start >= size:
            raise HTTPException(status_code=416, detail='Range not satisfiable')
        end = min(size - 1, start + length - 1)
        range_pair = (start, end)

    headers = {
        'Accept-Ranges': 'bytes',
        'Content-Disposition': f'attachment; filename="backup-{backup_id}.bck.zst"',
    }
    if backup.checksum_sha256:
        headers['X-Checksum-Sha256'] = backup.checksum_sha256

    if request.method == 'HEAD':
        if range_pair:
            start, end = range_pair
            headers['Content-Range'] = f'bytes {start}-{end}/{size}'
            headers['Content-Length'] = str(end - start + 1)
            return StreamingResponse(iter([]), status_code=206, headers=headers)
        headers['Content-Length'] = str(size)
        return StreamingResponse(iter([]), status_code=200, headers=headers)

    if range_pair:
        start, end = range_pair
        content_length = end - start + 1
        headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        headers['Content-Length'] = str(content_length)

        def chunks():
            pos = start
            remaining = content_length
            while remaining > 0:
                part_len = min(1024 * 1024, remaining)
                data = driver.read_range(backup.address, pos, part_len)
                if not data:
                    break
                pos += len(data)
                remaining -= len(data)
                yield data

        return StreamingResponse(
            chunks(),
            status_code=206,
            media_type='application/octet-stream',
            headers=headers
        )

    headers['Content-Length'] = str(size)
    stream = driver.read_stream(backup.address)
    if stream is None:
        raise HTTPException(status_code=404, detail='Backup file not found')
    return StreamingResponse(
        stream,
        status_code=200,
        media_type='application/octet-stream',
        headers=headers
    )


@backups.post('/{backup_id}/cancel', response_model=BackupModel)
def cancel_backup(
        backup_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        backup = backup_manager.cancel_backup(backup_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if backup is None:
        raise HTTPException(status_code=404, detail='Backup not found')
    return backup


@backups.post('/{backup_id}/restore')
def restore_backup(
        backup_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        model: BackupRestoreModel,
):
    if not model.confirm:
        raise HTTPException(status_code=400, detail='Restore must be confirmed')
    try:
        return backup_manager.restore(backup_id, selection_override=model.selection)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Restore failed: {e}", LoggerType.BACKUP)
        raise HTTPException(status_code=500, detail=str(e))
