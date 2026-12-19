#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

import time

from classes.configuration.configuration import EcosystemDatabaseConfiguration
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from repositories.storage_repository import StorageRepository
from models.backup_model import BackupCreateModel, BackupScheduleModel
from repositories.backup_repository import BackupRepository
from services.backup.classes.backup_manager import backup_manager
from services.backup.classes.components import validate_registry
from services.base_service import BaseService
from services.scheduler.classes.task_scheduler import scheduler
from services.scheduler.enums.schedule_frequency import ScheduleFrequency
from services.scheduler.models.task_schedule import TaskSchedule


TASK_PREFIX = 'backup_schedule_'


def task_name_for(schedule_id: int) -> str:
    return f'{TASK_PREFIX}{schedule_id}'


def remove_schedule_task(schedule_id: int):
    scheduler.remove_task(task_name_for(schedule_id))


def _schedule_callback(schedule_id: int):
    try:
        schedule = BackupRepository.get_schedule(schedule_id)
        if schedule is None or not schedule.enabled:
            return
        model = BackupCreateModel(
            storage_id=schedule.storage_id,
            preset=schedule.preset,
            selection=schedule.selection,
            compression_level=schedule.compression_level,
            schedule_id=schedule.id,
        )
        backup_manager.enqueue(model, trigger='schedule')
    except Exception as e:
        Logger.err(
            f"Scheduled backup #{schedule_id} failed to start: {e}",
            LoggerType.BACKUP,
            with_db=True,
        )


def register_schedule_task(schedule: BackupScheduleModel):
    remove_schedule_task(schedule.id)
    if not schedule.enabled:
        return False
    try:
        frequency = ScheduleFrequency(schedule.frequency.upper())
        return scheduler.add_task(
            func=lambda sid=schedule.id: _schedule_callback(sid),
            schedule_cfg=TaskSchedule(
                frequency=frequency,
                interval=max(1, int(schedule.interval or 1)),
                at_time=schedule.at_time or None,
            ),
            task_name=task_name_for(schedule.id),
        )
    except Exception as e:
        Logger.err(
            f"Failed to register backup schedule #{schedule.id}: {e}",
            LoggerType.BACKUP,
        )
        return False


class BackupService(BaseService):
    name = 'backup'
    title = 'Backup service'
    description = 'Runs backup tasks and schedules'

    def __init__(self, config: EcosystemDatabaseConfiguration):
        super().__init__(config)

    def health(self) -> tuple[bool, str | None]:
        if not self.running:
            return False, 'Service is stopped'
        if not backup_manager.worker_alive:
            return False, 'Backup worker is not running'
        return True, None

    def metrics(self) -> dict:
        schedules = BackupRepository.list_schedules()
        return {
            'worker_alive': backup_manager.worker_alive,
            'busy': backup_manager.is_busy,
            'current_backup_id': backup_manager.current_backup_id,
            'queue_size': backup_manager.queue_size,
            'schedules_total': len(schedules),
            'schedules_enabled': sum(1 for schedule in schedules if schedule.enabled),
        }

    def run(self):
        try:
            errors = validate_registry()
            for error in errors:
                Logger.err(f"Backup registry error: {error}", LoggerType.BACKUP)
            BackupRepository.mark_interrupted()
            self._cleanup_incomplete()
            backup_manager.start()
            for schedule in BackupRepository.list_schedules():
                if schedule.enabled:
                    register_schedule_task(schedule)
            Logger.info('Backup service started', LoggerType.BACKUP)
        except Exception as e:
            Logger.err(f"Backup service start error: {e}", LoggerType.BACKUP)

        while self.running:
            time.sleep(1)

    @staticmethod
    def _cleanup_incomplete():
        for storage in StorageRepository.get_storages(role='backup'):
            if not storage.active:
                continue
            try:
                driver = StorageFacade.driver(storage)
                removed = driver.cleanup_incomplete()
                if removed:
                    Logger.warn(
                        f"Storage '{storage.name}': cleaned {removed} incomplete backup upload(s)",
                        LoggerType.BACKUP,
                    )
            except Exception as e:
                Logger.warn(
                    f"Storage '{storage.name}': cleanup incomplete backups failed: {e}",
                    LoggerType.BACKUP,
                )

    def stop(self):
        self.running = False
