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

from datetime import datetime

from sqlalchemy import Float, cast, func
from sqlmodel import select, col, asc

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from database.session import read_session
from entities.sensor_history import SensorHistory
from models.sensor_history_model import SearchHistoryModel, SensorHistoryModel
from repositories.base_repository import BaseRepository

NUMERIC_VALUE_RE = r'^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$'


class SensorHistoryRepository(BaseRepository):
    @staticmethod
    def _to_model(row: SensorHistory) -> SensorHistoryModel:
        return SensorHistoryModel.model_validate(row.model_dump())

    @classmethod
    def get_last_record(cls, sensor_id: int) -> None | SensorHistoryModel:
        with read_session() as sess:
            try:
                last = sess.exec(
                    select(SensorHistory)
                    .where(SensorHistory.sensor_id == sensor_id)
                    .order_by(
                        col(SensorHistory.created).desc()
                    )
                    .limit(1)
                ).first()
                if isinstance(last, SensorHistory):
                    return cls._to_model(last)
                return None
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def get_last_before(cls, sensor_id: int, moment: datetime) -> None | SensorHistoryModel:
        """Последняя запись строго до moment (значение на начало диапазона)."""
        with read_session() as sess:
            try:
                last = sess.exec(
                    select(SensorHistory)
                    .where(SensorHistory.sensor_id == sensor_id)
                    .where(col(SensorHistory.created) < moment)
                    .order_by(col(SensorHistory.created).desc())
                    .limit(1)
                ).first()
                if isinstance(last, SensorHistory):
                    return cls._to_model(last)
                return None
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def get_last_upto(cls, sensor_id: int, moment: datetime) -> None | SensorHistoryModel:
        """Последняя запись не позже moment (значение на конец диапазона)."""
        with read_session() as sess:
            try:
                last = sess.exec(
                    select(SensorHistory)
                    .where(SensorHistory.sensor_id == sensor_id)
                    .where(col(SensorHistory.created) <= moment)
                    .order_by(col(SensorHistory.created).desc())
                    .limit(1)
                ).first()
                if isinstance(last, SensorHistory):
                    return cls._to_model(last)
                return None
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def get_raw_rows(cls, sensor_id: int, start: datetime, end: datetime) -> list[SensorHistoryModel]:
        with read_session() as sess:
            try:
                query = select(SensorHistory).where(
                    SensorHistory.sensor_id == sensor_id
                ).where(
                    col(SensorHistory.created).between(start, end)
                ).order_by(
                    asc(SensorHistory.created),
                    asc(SensorHistory.id)
                )
                history: list[SensorHistory] = sess.exec(query).all()
                return [cls._to_model(item) for item in history]
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return []

    @classmethod
    def count_rows(cls, sensor_id: int, start: datetime, end: datetime) -> int:
        with read_session() as sess:
            try:
                return int(sess.exec(
                    select(func.count())
                    .select_from(SensorHistory)
                    .where(SensorHistory.sensor_id == sensor_id)
                    .where(col(SensorHistory.created).between(start, end))
                ).one() or 0)
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return 0

    @classmethod
    def count_numeric_rows(cls, sensor_id: int, start: datetime, end: datetime) -> int:
        with read_session() as sess:
            try:
                return int(sess.exec(
                    select(func.count())
                    .select_from(SensorHistory)
                    .where(SensorHistory.sensor_id == sensor_id)
                    .where(col(SensorHistory.created).between(start, end))
                    .where(SensorHistory.value.is_not(None))
                    .where(SensorHistory.value.op('~')(NUMERIC_VALUE_RE))
                ).one() or 0)
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return 0

    @classmethod
    def get_numeric_buckets(
            cls,
            sensor_id: int,
            start: datetime,
            end: datetime,
            bucket_seconds: int
    ) -> list[dict]:
        """Агрегация числовой истории по временным бакетам: avg + min/max."""
        with read_session() as sess:
            try:
                epoch = func.extract('epoch', SensorHistory.created)
                bucket = func.floor(epoch / bucket_seconds) * bucket_seconds
                value_num = cast(SensorHistory.value, Float)
                stmt = (
                    select(
                        bucket.label('bucket'),
                        func.avg(value_num).label('avg'),
                        func.min(value_num).label('min'),
                        func.max(value_num).label('max'),
                        func.count().label('count'),
                    )
                    .where(SensorHistory.sensor_id == sensor_id)
                    .where(col(SensorHistory.created).between(start, end))
                    .where(SensorHistory.value.is_not(None))
                    .where(SensorHistory.value.op('~')(NUMERIC_VALUE_RE))
                    .group_by(bucket)
                    .order_by(bucket)
                )
                rows = sess.exec(stmt).all()
                return [
                    {
                        'bucket': float(row.bucket),
                        'avg': float(row.avg),
                        'min': float(row.min),
                        'max': float(row.max),
                        'count': int(row.count),
                    }
                    for row in rows
                ]
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return []

    @classmethod
    def get_sensor_history(cls, sensor_id: int, body: SearchHistoryModel):
        """Сырая история за диапазон (оставлено для совместимости)."""
        if body.range is None:
            return []
        return cls.get_raw_rows(sensor_id, body.range[0], body.range[1])
