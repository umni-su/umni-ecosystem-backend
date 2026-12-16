#  Copyright (C) 2025 Mikhail Sazanov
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

from fastapi import HTTPException

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.status import StorageStatusRegistry
from classes.storages.storage_factory import StorageFactory
from database.session import write_session, read_session
from entities.storage import StorageEntity
from models.storage_model import StorageModel, StorageModelBase
from repositories.base_repository import BaseRepository
from sqlmodel import select
from responses.success import SuccessResponse


class StorageRepository(BaseRepository):
    entity_class = StorageEntity
    model_class = StorageModel

    @classmethod
    def _enrich(cls, model: StorageModel) -> StorageModel:
        capabilities = sorted(StorageFactory.capabilities_for(model.type))
        status = StorageStatusRegistry.get(model.id) if model.id is not None else None
        return model.model_copy(update={
            "capabilities": capabilities,
            "online": status.online if status else None,
            "last_error": status.last_error if status else None,
            "checked_at": status.checked_at if status else None,
        })

    @classmethod
    def _prepare(cls, model: StorageModelBase, existing: StorageEntity | None = None):
        storage_type = (model.type or 'local').strip().lower()
        driver_class = StorageFactory.get(storage_type)
        if driver_class is None:
            raise HTTPException(status_code=400, detail=f"Unknown storage type: {storage_type}")

        if model.options is not None:
            options = dict(model.options)
        elif existing is not None and existing.options:
            options = dict(existing.options)
        else:
            options = {}

        if storage_type in ('local', 'nfs') and model.path:
            options['path'] = model.path

        # При обновлении сохраняем секреты, если UI не прислал их заново.
        if existing is not None and existing.type == storage_type and existing.options:
            for field_name, field_info in driver_class.options_model.model_fields.items():
                extra = field_info.json_schema_extra or {}
                if extra.get('sensitive') and not options.get(field_name) and existing.options.get(field_name):
                    options[field_name] = existing.options[field_name]

        try:
            driver = StorageFactory.build(storage_type, options)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid storage options: {e}")

        ok, error = driver.check()
        if not ok:
            raise HTTPException(status_code=400, detail=error or 'Storage is not available')

        stored_options = driver.options.model_dump()
        path = stored_options.get('path') if storage_type in ('local', 'nfs') else None
        return storage_type, stored_options, path

    @classmethod
    def get_storages(cls, role: str | None = None) -> list[StorageModel]:
        with read_session() as sess:
            try:
                storages_orm = sess.exec(
                    select(StorageEntity)
                ).all()
                storages = [
                    cls._enrich(StorageModel.model_validate(
                        storage.to_dict()
                    ))
                    for storage in storages_orm
                ]
                if role:
                    storages = [s for s in storages if role in (s.capabilities or [])]
                return storages
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return []

    @classmethod
    def get_storage(cls, storage_id: int) -> StorageModel | None:
        with read_session() as sess:
            try:
                storage = sess.get(StorageEntity, storage_id)
                if storage is None:
                    return None
                return cls._enrich(StorageModel.model_validate(
                    storage.to_dict()
                ))
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return None

    @classmethod
    def add_storage(cls, model: StorageModelBase) -> StorageModel:
        storage_type, options, path = cls._prepare(model)
        try:
            with write_session() as sess:
                storage = StorageEntity()
                storage.name = model.name
                storage.type = storage_type
                storage.options = options
                storage.path = path
                storage.active = model.active
                sess.add(storage)
                sess.flush()
                sess.refresh(storage)
                return cls._enrich(StorageModel.model_validate(
                    storage.to_dict()
                ))
        except HTTPException:
            raise
        except Exception as e:
            Logger.err(str(e), LoggerType.APP)
            raise HTTPException(status_code=400, detail=str(e))

    @classmethod
    def update_storage(cls, model: StorageModel) -> StorageModel | None:
        try:
            with write_session() as sess:
                storage = sess.get(StorageEntity, model.id)
                if not storage:
                    return None
                storage_type, options, path = cls._prepare(model, existing=storage)
                storage.name = model.name
                storage.type = storage_type
                storage.options = options
                storage.path = path
                storage.active = model.active
                sess.add(storage)
                sess.flush()
                sess.refresh(storage)
                # Настройки изменились — следующая проверка должна дать свежий статус и usage.
                StorageStatusRegistry.remove(storage.id)
                return cls._enrich(StorageModel.model_validate(
                    storage.to_dict()
                ))
        except HTTPException:
            raise
        except Exception as e:
            Logger.err(str(e), LoggerType.APP)
            raise HTTPException(status_code=400, detail=str(e))

    @classmethod
    def delete_storage(cls, storage_id: int):
        from entities.camera import CameraEntity

        from entities.backup import BackupEntity, BackupScheduleEntity

        with read_session() as sess:
            camera = sess.exec(
                select(CameraEntity).where(CameraEntity.storage_id == storage_id)
            ).first()
            if camera is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Storage is used by camera '{camera.name}'",
                )
            schedule = sess.exec(
                select(BackupScheduleEntity).where(BackupScheduleEntity.storage_id == storage_id)
            ).first()
            if schedule is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Storage is used by backup schedule '{schedule.name}'",
                )
            backup = sess.exec(
                select(BackupEntity).where(BackupEntity.storage_id == storage_id)
            ).first()
            if backup is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Storage is used by backup history",
                )
        try:
            with write_session() as sess:
                storage = sess.get(StorageEntity, storage_id)
                if storage is not None:
                    sess.delete(storage)
                StorageStatusRegistry.remove(storage_id)
                return SuccessResponse(success=True)
        except Exception as e:
            Logger.err(str(e), LoggerType.APP)
            raise HTTPException(status_code=400, detail=str(e))
