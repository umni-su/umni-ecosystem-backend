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

import math
from datetime import datetime, timedelta

from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from models.sensor_history_model import (
    SearchHistoryModel,
    SensorHistoryPoint,
    SensorHistoryRange,
    SensorHistoryResponse,
    SensorHistorySensor,
    SensorHistoryStats,
)
from repositories.sensor_history_repository import SensorHistoryRepository

MAX_POINTS = 1000
DEFAULT_WINDOW_HOURS = 24

NUMERIC_COMPONENTS = {
    'number', 'float', 'setpoint', 'temperature', 'humidity', 'pressure',
    'battery', 'energy', 'power', 'voltage', 'current', 'co2', 'illuminance',
    'ai', 'ntc', 'brightness', 'color_temp', 'fan',
}
BINARY_COMPONENTS = {
    'switch', 'boolean', 'motion', 'contact', 'alarm', 'lock',
}
COLOR_COMPONENTS = {
    'rgb', 'rgba', 'color_hex',
}
ENUM_COMPONENTS = {
    'input', 'string',
}


class SensorHistoryChart:
    """Сборка данных и метаданных истории сенсора для графика ECharts."""

    def __init__(self, sensor):
        self.sensor = sensor

    # ---------- Классификация сенсора ----------

    @staticmethod
    def _enum_values(sensor) -> list[str] | None:
        options = sensor.options or {}
        raw = options.get('values')
        if raw is None:
            return None
        parsed = DeviceSensorTypeEnum.parse_enum_values(raw)
        if not parsed:
            return None
        # Диапазон {min,max,scale,step} — это не перечисление режимов.
        if {'min', 'max'} <= set(parsed):
            return None
        return parsed

    @classmethod
    def classify(cls, sensor) -> tuple[str, list[str] | None]:
        component = sensor.ui_component
        values = cls._enum_values(sensor)

        if component in BINARY_COMPONENTS:
            return 'binary', None
        if component in COLOR_COMPONENTS:
            return 'color', None
        if component in NUMERIC_COMPONENTS:
            return 'numeric', None
        if component == 'light':
            options_values = (sensor.options or {}).get('values')
            if isinstance(options_values, dict) and 'min' in options_values and 'max' in options_values:
                return 'numeric', None
            return 'binary', None
        if component in ENUM_COMPONENTS:
            if values:
                return 'enum', values
            return 'unsupported', None
        if sensor.role == 'color':
            return 'color', None
        if values:
            return 'enum', values
        return 'unsupported', None

    def _sensor_meta(self, kind: str, categories: list[str] | None) -> SensorHistorySensor:
        sensor = self.sensor
        return SensorHistorySensor(
            id=int(sensor.id or 0),
            name=sensor.visible_name or sensor.name,
            unit=sensor.unit,
            role=sensor.role or sensor.default_role,
            icon=sensor.icon or sensor.type_icon,
            kind=kind,
            categories=categories,
        )

    # ---------- Утилиты ----------

    @staticmethod
    def _normalize_dt(value: datetime) -> datetime:
        """Колонка created — локальное naive-время; aware-вход приводим к локальному."""
        if value.tzinfo is not None:
            return value.astimezone().replace(tzinfo=None)
        return value

    @staticmethod
    def _to_ms(value: datetime) -> int:
        return int(value.timestamp() * 1000)

    @staticmethod
    def _to_float(value) -> float | None:
        if value is None:
            return None
        try:
            result = float(str(value).strip())
        except (TypeError, ValueError):
            return None
        if not math.isfinite(result):
            return None
        return result

    @staticmethod
    def _to_binary(value) -> int | None:
        if value is None:
            return None
        text = str(value).strip().lower()
        if text in ('1', 'true', 'on', 'yes', 'open'):
            return 1
        if text in ('0', 'false', 'off', 'no', 'closed'):
            return 0
        try:
            number = float(text)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        return 0 if number == 0 else 1

    @staticmethod
    def _round(value: float | None) -> float | None:
        if value is None:
            return None
        return round(float(value), 4)

    def _resolve_range(self, sensor_id: int, body: SearchHistoryModel) -> tuple[datetime, datetime]:
        if body.range is not None:
            start = self._normalize_dt(body.range[0])
            end = self._normalize_dt(body.range[1])
            if end <= start:
                raise ValueError('Invalid range: end must be greater than start')
            return start, end

        # Без явного диапазона — окно по последним данным (конец = последняя запись).
        last = SensorHistoryRepository.get_last_record(sensor_id)
        end = last.created if last is not None else datetime.now()
        start = end - timedelta(hours=DEFAULT_WINDOW_HOURS)
        return start, end

    @staticmethod
    def _response(
            meta: SensorHistorySensor,
            start: datetime,
            end: datetime,
            stats: SensorHistoryStats,
            points: list[SensorHistoryPoint],
            aggregated: bool = False,
            bucket_seconds: int | None = None,
    ) -> SensorHistoryResponse:
        return SensorHistoryResponse(
            sensor=meta,
            range=SensorHistoryRange(start=start, end=end),
            stats=stats,
            points=points,
            aggregated=aggregated,
            bucket_seconds=bucket_seconds,
        )

    # ---------- Точка входа ----------

    def build(self, body: SearchHistoryModel) -> SensorHistoryResponse:
        sensor_id = int(self.sensor.id or 0)
        start, end = self._resolve_range(sensor_id, body)
        kind, categories = self.classify(self.sensor)
        meta = self._sensor_meta(kind, categories)

        if kind == 'unsupported':
            return self._response(meta, start, end, SensorHistoryStats(), [])

        if kind == 'numeric':
            return self._build_numeric(sensor_id, start, end, meta)
        if kind == 'binary':
            return self._build_binary(sensor_id, start, end, meta)
        if kind == 'enum':
            return self._build_enum(sensor_id, start, end, meta, categories or [])
        return self._build_color(sensor_id, start, end, meta)

    # ---------- Числовые сенсоры ----------

    def _build_numeric(
            self,
            sensor_id: int,
            start: datetime,
            end: datetime,
            meta: SensorHistorySensor,
    ) -> SensorHistoryResponse:
        start_ms = self._to_ms(start)
        end_ms = self._to_ms(end)
        count = SensorHistoryRepository.count_numeric_rows(sensor_id, start, end)

        points: list[SensorHistoryPoint] = []
        aggregated = False
        bucket_seconds: int | None = None
        stats_min = stats_max = stats_avg = None
        stats_count = 0

        if count <= MAX_POINTS:
            rows = SensorHistoryRepository.get_raw_rows(sensor_id, start, end)
            values: list[float] = []
            for row in rows:
                value = self._to_float(row.value)
                if value is None:
                    continue
                value = self._round(value)
                values.append(value)
                points.append(SensorHistoryPoint(t=self._to_ms(row.created), v=value))
            stats_count = len(values)
            if values:
                stats_min = min(values)
                stats_max = max(values)
                stats_avg = self._round(sum(values) / len(values))
        else:
            aggregated = True
            span_seconds = max((end - start).total_seconds(), 1)
            bucket_seconds = max(1, int(math.ceil(span_seconds / MAX_POINTS)))
            buckets = SensorHistoryRepository.get_numeric_buckets(
                sensor_id, start, end, bucket_seconds
            )
            weighted_sum = 0.0
            weighted_count = 0
            for bucket in buckets:
                t = int(round(bucket['bucket'] * 1000))
                if t < start_ms:
                    t = start_ms
                avg = self._round(bucket['avg'])
                b_min = self._round(bucket['min'])
                b_max = self._round(bucket['max'])
                points.append(SensorHistoryPoint(t=t, v=avg, min=b_min, max=b_max))
                weighted_sum += bucket['avg'] * bucket['count']
                weighted_count += bucket['count']
                if stats_min is None or bucket['min'] < stats_min:
                    stats_min = bucket['min']
                if stats_max is None or bucket['max'] > stats_max:
                    stats_max = bucket['max']
            stats_count = weighted_count
            if weighted_count > 0:
                stats_avg = self._round(weighted_sum / weighted_count)
                stats_min = self._round(stats_min)
                stats_max = self._round(stats_max)

        before = SensorHistoryRepository.get_last_before(sensor_id, start)
        before_val = self._round(self._to_float(before.value)) if before is not None else None
        last_rec = SensorHistoryRepository.get_last_upto(sensor_id, end)
        last_val = self._round(self._to_float(last_rec.value)) if last_rec is not None else None

        # Перенос последнего известного значения на начало диапазона.
        if before_val is not None and (not points or points[0].t > start_ms):
            points.insert(0, SensorHistoryPoint(t=start_ms, v=before_val))

        if not aggregated:
            end_val = last_val if last_val is not None else (points[-1].v if points else None)
            if end_val is not None:
                if not points:
                    points = [SensorHistoryPoint(t=start_ms, v=end_val)]
                    if end_ms > start_ms:
                        points.append(SensorHistoryPoint(t=end_ms, v=end_val))
                elif points[-1].t < end_ms:
                    points.append(SensorHistoryPoint(t=end_ms, v=end_val))
            if stats_count == 0 and points:
                carry_val = points[-1].v
                stats_min = stats_max = stats_avg = carry_val

        if last_val is None and points:
            last_val = points[-1].v

        stats = SensorHistoryStats(
            min=stats_min,
            max=stats_max,
            avg=stats_avg,
            last=last_val,
            count=stats_count,
        )
        return self._response(
            meta, start, end, stats, points,
            aggregated=aggregated,
            bucket_seconds=bucket_seconds,
        )

    # ---------- Бинарные сенсоры ----------

    def _build_binary(
            self,
            sensor_id: int,
            start: datetime,
            end: datetime,
            meta: SensorHistorySensor,
    ) -> SensorHistoryResponse:
        start_ms = self._to_ms(start)
        end_ms = self._to_ms(end)
        rows = SensorHistoryRepository.get_raw_rows(sensor_id, start, end)

        points: list[SensorHistoryPoint] = []
        transitions = 0
        for row in rows:
            value = self._to_binary(row.value)
            if value is None:
                continue
            transitions += 1
            points.append(SensorHistoryPoint(t=self._to_ms(row.created), v=value))

        before = SensorHistoryRepository.get_last_before(sensor_id, start)
        before_val = self._to_binary(before.value) if before is not None else None
        if before_val is not None and (not points or points[0].t > start_ms):
            points.insert(0, SensorHistoryPoint(t=start_ms, v=before_val))

        last_rec = SensorHistoryRepository.get_last_upto(sensor_id, end)
        last_val = self._to_binary(last_rec.value) if last_rec is not None else None
        if last_val is None and points:
            last_val = points[-1].v

        if last_val is not None:
            if not points:
                points = [SensorHistoryPoint(t=start_ms, v=last_val)]
                if end_ms > start_ms:
                    points.append(SensorHistoryPoint(t=end_ms, v=last_val))
            elif points[-1].t < end_ms:
                points.append(SensorHistoryPoint(t=end_ms, v=last_val))

        stats = SensorHistoryStats(count=transitions, last=last_val)
        if points:
            stats.min = min(p.v for p in points)
            stats.max = max(p.v for p in points)
            # Доля времени во включённом состоянии.
            on_ms = 0
            total_ms = 0
            for index, point in enumerate(points):
                seg_end = points[index + 1].t if index + 1 < len(points) else end_ms
                duration = seg_end - point.t
                if duration <= 0:
                    continue
                total_ms += duration
                if point.v == 1:
                    on_ms += duration
            if total_ms > 0:
                stats.avg = self._round(on_ms / total_ms)

        return self._response(meta, start, end, stats, points)

    # ---------- Enum-сенсоры ----------

    def _build_enum(
            self,
            sensor_id: int,
            start: datetime,
            end: datetime,
            meta: SensorHistorySensor,
            categories: list[str],
    ) -> SensorHistoryResponse:
        start_ms = self._to_ms(start)
        end_ms = self._to_ms(end)
        rows = SensorHistoryRepository.get_raw_rows(sensor_id, start, end)

        points: list[SensorHistoryPoint] = []
        transitions = 0
        seen: list[str] = []

        def add_category(value: str):
            if value not in seen:
                seen.append(value)

        for row in rows:
            if row.value is None:
                continue
            value = str(row.value)
            transitions += 1
            add_category(value)
            points.append(SensorHistoryPoint(t=self._to_ms(row.created), v=value))

        before = SensorHistoryRepository.get_last_before(sensor_id, start)
        before_val = str(before.value) if before is not None and before.value is not None else None
        if before_val is not None:
            add_category(before_val)
            if not points or points[0].t > start_ms:
                points.insert(0, SensorHistoryPoint(t=start_ms, v=before_val))

        last_rec = SensorHistoryRepository.get_last_upto(sensor_id, end)
        last_val = str(last_rec.value) if last_rec is not None and last_rec.value is not None else None
        if last_val is not None:
            add_category(last_val)
            if not points:
                points = [SensorHistoryPoint(t=start_ms, v=last_val)]
                if end_ms > start_ms:
                    points.append(SensorHistoryPoint(t=end_ms, v=last_val))
            elif points[-1].t < end_ms:
                points.append(SensorHistoryPoint(t=end_ms, v=last_val))

        if last_val is None and points:
            last_val = str(points[-1].v)

        for value in seen:
            if value not in categories:
                categories.append(value)
        meta.categories = categories

        stats = SensorHistoryStats(count=transitions, last=last_val)
        return self._response(meta, start, end, stats, points)

    # ---------- Цветовые сенсоры ----------

    def _build_color(
            self,
            sensor_id: int,
            start: datetime,
            end: datetime,
            meta: SensorHistorySensor,
    ) -> SensorHistoryResponse:
        start_ms = self._to_ms(start)
        rows = SensorHistoryRepository.get_raw_rows(sensor_id, start, end)

        points: list[SensorHistoryPoint] = []
        transitions = 0
        for row in rows:
            if row.value is None:
                continue
            transitions += 1
            points.append(SensorHistoryPoint(t=self._to_ms(row.created), v=str(row.value)))

        before = SensorHistoryRepository.get_last_before(sensor_id, start)
        before_val = str(before.value) if before is not None and before.value is not None else None
        if before_val is not None and (not points or points[0].t > start_ms):
            points.insert(0, SensorHistoryPoint(t=start_ms, v=before_val))

        last_rec = SensorHistoryRepository.get_last_upto(sensor_id, end)
        last_val = str(last_rec.value) if last_rec is not None and last_rec.value is not None else None
        if last_val is None and points:
            last_val = str(points[-1].v)
        if not points and last_val is not None:
            points = [SensorHistoryPoint(t=start_ms, v=last_val)]

        stats = SensorHistoryStats(count=transitions, last=last_val)
        return self._response(meta, start, end, stats, points)
