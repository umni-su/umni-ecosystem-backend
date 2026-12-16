#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import select

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from database.session import read_session, write_session
from entities.backup import BackupEntity, BackupScheduleEntity
from entities.enums.backup_enums import BackupStatus
from models.backup_model import (
    BackupModel,
    BackupScheduleBaseModel,
    BackupScheduleModel,
    BackupCreateModel
)
from models.pagination_model import PageParams, PaginatedResponse
from repositories.storage_repository import StorageRepository


class BackupRepository:
    @staticmethod
    def validate_storage(storage_id: int):
        storage = StorageRepository.get_storage(storage_id)
        if storage is None:
            raise HTTPException(status_code=404, detail='Storage not found')
        if not storage.active:
            raise HTTPException(status_code=400, detail='Storage is inactive')
        if 'backup' not in (storage.capabilities or []):
            raise HTTPException(status_code=400, detail='Storage does not support backup')
        return storage

    @staticmethod
    def check_storage_usable(storage_id: int):
        storage = BackupRepository.validate_storage(storage_id)
        try:
            driver = StorageFacade.driver(storage)
            ok, error = driver.check()
        except Exception as e:
            ok, error = False, str(e)
        if not ok:
            raise HTTPException(status_code=400, detail=error or 'Storage is not available')
        return storage, driver

    @staticmethod
    def schedule_to_model(entity: BackupScheduleEntity) -> BackupScheduleModel:
        return BackupScheduleModel.model_validate(entity.to_dict())

    @staticmethod
    def backup_to_model(entity: BackupEntity) -> BackupModel:
        return BackupModel.model_validate(entity.to_dict())

    @staticmethod
    def list_schedules() -> list[BackupScheduleModel]:
        with read_session() as sess:
            rows = sess.exec(select(BackupScheduleEntity).order_by(BackupScheduleEntity.id)).all()
            return [BackupRepository.schedule_to_model(r) for r in rows]

    @staticmethod
    def get_schedule(schedule_id: int) -> BackupScheduleModel | None:
        with read_session() as sess:
            entity = sess.get(BackupScheduleEntity, schedule_id)
            return BackupRepository.schedule_to_model(entity) if entity else None

    @staticmethod
    def create_schedule(model: BackupScheduleBaseModel) -> BackupScheduleModel:
        BackupRepository.validate_storage(model.storage_id)
        with write_session() as sess:
            entity = BackupScheduleEntity()
            for key, value in model.model_dump().items():
                setattr(entity, key, value)
            sess.add(entity)
            sess.flush()
            sess.refresh(entity)
            return BackupRepository.schedule_to_model(entity)

    @staticmethod
    def update_schedule(schedule_id: int, model: BackupScheduleBaseModel) -> BackupScheduleModel | None:
        BackupRepository.validate_storage(model.storage_id)
        with write_session() as sess:
            entity = sess.get(BackupScheduleEntity, schedule_id)
            if entity is None:
                return None
            for key, value in model.model_dump().items():
                setattr(entity, key, value)
            sess.add(entity)
            sess.flush()
            sess.refresh(entity)
            return BackupRepository.schedule_to_model(entity)

    @staticmethod
    def delete_schedule(schedule_id: int) -> bool:
        with write_session() as sess:
            entity = sess.get(BackupScheduleEntity, schedule_id)
            if entity is None:
                return False
            sess.delete(entity)
            return True

    @staticmethod
    def list_backups(params: PageParams) -> PaginatedResponse[BackupModel]:
        with read_session() as sess:
            total = sess.exec(select(func.count()).select_from(BackupEntity)).one()
            rows = sess.exec(
                select(BackupEntity)
                .order_by(BackupEntity.id.desc())
                .offset((params.page - 1) * params.size)
                .limit(params.size)
            ).all()
            items = [BackupRepository.backup_to_model(r) for r in rows]
            return PaginatedResponse.create(items, total, params.page, params.size)

    @staticmethod
    def get_backup(backup_id: int) -> BackupModel | None:
        with read_session() as sess:
            entity = sess.get(BackupEntity, backup_id)
            return BackupRepository.backup_to_model(entity) if entity else None

    @staticmethod
    def create_backup(model: BackupCreateModel, trigger: str) -> BackupModel:
        BackupRepository.validate_storage(model.storage_id)
        with write_session() as sess:
            entity = BackupEntity()
            entity.storage_id = model.storage_id
            entity.schedule_id = model.schedule_id
            entity.trigger = trigger
            entity.preset = model.preset
            entity.selection = model.selection
            entity.status = BackupStatus.PENDING.value
            entity.format_version = 1
            entity.stats = {'compression_level': model.compression_level}
            sess.add(entity)
            sess.flush()
            sess.refresh(entity)
            return BackupRepository.backup_to_model(entity)

    @staticmethod
    def update_backup(backup_id: int, **fields) -> BackupModel | None:
        with write_session() as sess:
            entity = sess.get(BackupEntity, backup_id)
            if entity is None:
                return None
            for key, value in fields.items():
                setattr(entity, key, value)
            sess.add(entity)
            sess.flush()
            sess.refresh(entity)
            return BackupRepository.backup_to_model(entity)

    @staticmethod
    def update_progress(backup_id: int, progress: dict):
        try:
            with write_session() as sess:
                entity = sess.get(BackupEntity, backup_id)
                if entity is None or entity.status != BackupStatus.RUNNING.value:
                    return
                stats = dict(entity.stats or {})
                stats['progress'] = progress
                entity.stats = stats
                sess.add(entity)
        except Exception as e:
            Logger.warn(f"Failed to update backup #{backup_id} progress: {e}", LoggerType.BACKUP)

    @staticmethod
    def delete_backup(backup_id: int) -> bool:
        with write_session() as sess:
            entity = sess.get(BackupEntity, backup_id)
            if entity is None:
                return False
            sess.delete(entity)
            return True

    @staticmethod
    def mark_interrupted():
        with write_session() as sess:
            rows = sess.exec(
                select(BackupEntity).where(
                    BackupEntity.status.in_([BackupStatus.PENDING.value, BackupStatus.RUNNING.value])
                )
            ).all()
            now = datetime.now()
            for row in rows:
                row.status = BackupStatus.FAILED.value
                row.error = 'Interrupted by application restart'
                row.finished_at = now
            for row in rows:
                sess.add(row)
        if rows:
            Logger.warn(f"Marked {len(rows)} interrupted backups as failed",
                        LoggerType.BACKUP, with_db=True)
