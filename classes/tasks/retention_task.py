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

from datetime import datetime, timedelta

from sqlmodel import delete, select, col

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from config.dependencies import get_ecosystem
from database.session import write_session
from entities.configuration import ConfigurationKeys
from entities.log_entry import LogEntity
from entities.notification_queue import NotificationQueueEntity
from entities.rule_execution import RuleExecutionEntity
from entities.sensor_history import SensorHistory

BATCH_SIZE = 5000

RETENTION_TABLES = [
    (ConfigurationKeys.STORAGE_SENSOR_HISTORY_RETENTION_DAYS, SensorHistory, SensorHistory.created),
    (ConfigurationKeys.STORAGE_LOGS_RETENTION_DAYS, LogEntity, LogEntity.timestamp),
    (ConfigurationKeys.STORAGE_RULE_EXECUTIONS_RETENTION_DAYS, RuleExecutionEntity, RuleExecutionEntity.started_at),
    (ConfigurationKeys.STORAGE_NOTIFICATION_QUEUE_RETENTION_DAYS, NotificationQueueEntity, NotificationQueueEntity.created),
]


def delete_older_than(entity, column, days: int) -> int:
    """Удаляет записи старше days батчами, чтобы не держать длинную транзакцию."""
    cutoff = datetime.now() - timedelta(days=days)
    deleted = 0
    while True:
        with write_session() as sess:
            ids = sess.exec(
                select(entity.id)
                .where(col(column) < cutoff)
                .limit(BATCH_SIZE)
            ).all()
            if not ids:
                return deleted
            sess.exec(delete(entity).where(col(entity.id).in_(ids)))
        deleted += len(ids)
        if len(ids) < BATCH_SIZE:
            return deleted


def run_retention():
    for key, entity, column in RETENTION_TABLES:
        setting = get_ecosystem().config.get_setting(key)
        try:
            days = int(setting.value)
        except (AttributeError, TypeError, ValueError):
            days = 0
        if days <= 0:
            continue
        try:
            deleted = delete_older_than(entity, column, days)
            Logger.info(
                f'Retention: removed {deleted} rows from {entity.__tablename__} older than {days} days',
                LoggerType.APP
            )
        except Exception as e:
            Logger.err(f'Retention failed for {entity.__tablename__}: {e}', LoggerType.APP)
