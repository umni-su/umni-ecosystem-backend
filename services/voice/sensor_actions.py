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

from dataclasses import dataclass
from typing import Any

from sqlmodel import select

from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from database.session import read_session
from entities.device import DeviceEntity
from entities.sensor_entity import SensorEntity
from models.presence_model import PresenceZoneModel
from services.voice.normalization import normalize_voice_text

CATEGORY_KEYWORDS = {
    'temperature': ('температур', 'градус'),
    'humidity': ('влажност', 'влажн'),
    'pressure': ('давлени', 'давлен'),
    'co2': ('co2', 'углекисл'),
    'illuminance': ('освещ', 'люкс'),
    'battery': ('батаре', 'заряд'),
    'energy': ('энерг', 'мощност', 'напряжени'),
}
CATEGORY_LABELS = {
    'temperature': 'Температура',
    'humidity': 'Влажность',
    'pressure': 'Давление',
    'co2': 'CO₂',
    'illuminance': 'Освещённость',
    'battery': 'Заряд',
    'energy': 'Энергия',
}
CATEGORY_GENITIVE = {
    'temperature': 'температуры',
    'humidity': 'влажности',
    'pressure': 'давления',
    'co2': 'CO₂',
    'illuminance': 'освещённости',
    'battery': 'заряда',
    'energy': 'энергии',
}
DEFAULT_UNITS = {
    'temperature': '°C',
    'humidity': '%',
    'pressure': 'гПа',
    'co2': 'ppm',
    'illuminance': 'лк',
    'battery': '%',
}
MAX_REPLY_READINGS = 12


@dataclass(frozen=True)
class VoiceSensorReading:
    sensor_id: int
    sensor_name: str
    sensor_identifier: str | None
    capability: str | None
    role: str | None
    sensor_type: int | None
    device_id: int
    device_name: str
    online: bool
    value: str
    unit: str | None
    category: str | None
    labels: tuple[str, ...]

    @property
    def formatted_value(self) -> str:
        return f'{self.value} {self.unit}'.strip() if self.unit else self.value

    def display_label(self) -> str:
        sensor_norm = normalize_voice_text(self.sensor_name)
        device_norm = normalize_voice_text(self.device_name)
        if not self.device_name or device_norm in sensor_norm:
            return self.sensor_name
        return f'{self.sensor_name} ({self.device_name})'

    def as_dict(self, zone: PresenceZoneModel | None = None) -> dict[str, Any]:
        return {
            'sensor_id': self.sensor_id,
            'sensor_name': self.sensor_name,
            'sensor_identifier': self.sensor_identifier,
            'capability': self.capability,
            'role': self.role,
            'device_id': self.device_id,
            'device_name': self.device_name,
            'online': self.online,
            'value': self.value,
            'unit': self.unit,
            'formatted_value': self.formatted_value,
            'category': self.category,
            'zone_id': zone.id if zone is not None else None,
            'zone_name': zone.name if zone is not None else None,
        }


@dataclass
class VoiceSensorResult:
    reply: str
    args: dict[str, Any]
    action: str = 'state'
    executed: bool = False


class VoiceSensorService:
    """Интент чтения показаний датчиков (температура, влажность и др.)."""

    @classmethod
    def _load_readings(cls) -> list[VoiceSensorReading]:
        with read_session() as session:
            devices = {
                device.id: device
                for device in session.exec(select(DeviceEntity)).all()
            }
            sensors = session.exec(
                select(SensorEntity).where(SensorEntity.active == True)
            ).all()
            readings = []
            for sensor in sensors:
                device = devices.get(sensor.device_id)
                if device is None or sensor.value is None:
                    continue
                value = str(sensor.value).strip()
                if not value or value.lower() == 'none':
                    continue
                sensor_name = (
                    sensor.visible_name
                    or sensor.name
                    or sensor.identifier
                    or f'Датчик #{sensor.id}'
                )
                device_name = device.title or device.name or f'Устройство #{device.id}'
                raw_labels = [
                    sensor.visible_name,
                    sensor.name,
                    sensor.identifier,
                    device.title,
                    device.name,
                ]
                labels = {
                    normalize_voice_text(label)
                    for label in raw_labels
                    if label
                }
                category = cls._classify_category(sensor)
                unit = sensor.unit or DEFAULT_UNITS.get(category)
                readings.append(VoiceSensorReading(
                    sensor_id=sensor.id,
                    sensor_name=sensor_name,
                    sensor_identifier=sensor.identifier,
                    capability=sensor.capability,
                    role=sensor.role,
                    sensor_type=sensor.type,
                    device_id=device.id,
                    device_name=device_name,
                    online=bool(device.online),
                    value=value,
                    unit=unit,
                    category=category,
                    labels=tuple(sorted(
                        (label for label in labels if len(label) >= 3),
                        key=len,
                        reverse=True,
                    )),
                ))
            return readings

    @staticmethod
    def _classify_category(sensor: SensorEntity) -> str | None:
        try:
            stype = DeviceSensorTypeEnum(sensor.type)
        except (TypeError, ValueError):
            stype = None
        if stype in (
            DeviceSensorTypeEnum.TEMPERATURE,
            DeviceSensorTypeEnum.NTC,
        ):
            return 'temperature'
        if stype == DeviceSensorTypeEnum.HUMIDITY:
            return 'humidity'
        if stype == DeviceSensorTypeEnum.PRESSURE:
            return 'pressure'
        if stype == DeviceSensorTypeEnum.CO2:
            return 'co2'
        if stype == DeviceSensorTypeEnum.ILLUMINANCE:
            return 'illuminance'
        if stype == DeviceSensorTypeEnum.BATTERY:
            return 'battery'
        if stype in (
            DeviceSensorTypeEnum.POWER,
            DeviceSensorTypeEnum.ENERGY,
            DeviceSensorTypeEnum.VOLTAGE,
            DeviceSensorTypeEnum.CURRENT,
        ):
            return 'energy'
        if stype == DeviceSensorTypeEnum.SETPOINT:
            return None
        role = (sensor.role or '').lower()
        if 'temperature' in role or role == 'temp':
            return 'temperature'
        if 'humidity' in role:
            return 'humidity'
        if 'pressure' in role:
            return 'pressure'
        if 'co2' in role:
            return 'co2'
        if 'illuminance' in role:
            return 'illuminance'
        if 'battery' in role:
            return 'battery'
        return None

    @staticmethod
    def _requested_categories(normalized: str) -> set[str]:
        return {
            category
            for category, keywords in CATEGORY_KEYWORDS.items()
            if any(keyword in normalized for keyword in keywords)
        }

    @staticmethod
    def _readings_in_zone(zone: PresenceZoneModel,
                          readings: list[VoiceSensorReading]) -> list[VoiceSensorReading]:
        sensor_ids = set()
        device_ids = set()
        for binding in zone.bindings or []:
            if not binding.active:
                continue
            if binding.entity_type == 'sensor':
                sensor_ids.add(binding.entity_id)
            elif binding.entity_type == 'device':
                device_ids.add(binding.entity_id)
        return [
            reading
            for reading in readings
            if reading.sensor_id in sensor_ids or reading.device_id in device_ids
        ]

    @staticmethod
    def _common_prefix(left: str, right: str) -> int:
        common = 0
        for left_char, right_char in zip(left, right):
            if left_char != right_char:
                break
            common += 1
        return common

    @classmethod
    def _label_matches(cls, readings: list[VoiceSensorReading],
                       normalized: str, tokens: list[str],
                       token_match: bool = True) -> list[VoiceSensorReading]:
        scored = []
        for reading in readings:
            best = 0
            for label in reading.labels:
                if label in normalized:
                    best = max(best, 100 + len(label) * 10)
                    continue
                if not token_match:
                    continue
                for label_token in label.split():
                    if len(label_token) < 4:
                        continue
                    for token in tokens:
                        if len(token) < 4:
                            continue
                        common = cls._common_prefix(label_token, token)
                        if common >= 4:
                            best = max(best, common)
            if best:
                scored.append((best, reading))
        if not scored:
            return []
        top = max(score for score, _reading in scored)
        return [reading for score, reading in scored if score == top]

    @staticmethod
    def _category_genitive(categories: set[str]) -> str:
        names = [CATEGORY_GENITIVE[item] for item in categories if item in CATEGORY_GENITIVE]
        if not names:
            return 'с показаниями'
        if len(names) == 1:
            return names[0]
        return ', '.join(names[:-1]) + ' и ' + names[-1]

    @classmethod
    def _entry_text(cls, reading: VoiceSensorReading,
                    categories: set[str]) -> str:
        if categories and reading.category in CATEGORY_LABELS:
            label = CATEGORY_LABELS[reading.category]
            return (
                f'{label} ({reading.device_name} / {reading.sensor_name})'
                f' — {reading.formatted_value}'
            )
        return f'{reading.display_label()} — {reading.formatted_value}'

    @classmethod
    def _format_readings(cls, readings: list[VoiceSensorReading],
                         categories: set[str]) -> str:
        lines = [
            cls._entry_text(reading, categories)
            for reading in readings[:MAX_REPLY_READINGS]
        ]
        suffix = ''
        if len(readings) > MAX_REPLY_READINGS:
            suffix = f'; и ещё {len(readings) - MAX_REPLY_READINGS}'
        return '; '.join(lines) + suffix

    @classmethod
    def _base_args(cls, categories: set[str]) -> dict[str, Any]:
        return {
            'zone_id': None,
            'categories': sorted(categories),
            'readings': [],
        }

    @classmethod
    def _no_readings_reply(cls, zone: PresenceZoneModel | None,
                           categories: set[str]) -> str:
        if categories:
            suffix = f'датчиков {cls._category_genitive(categories)}'
        else:
            suffix = 'датчиков с показаниями'
        if zone is not None:
            return f'В зоне «{zone.name}» нет {suffix}.'
        return f'Не нашёл {suffix}.'

    @classmethod
    def state(cls, text: str, zone: PresenceZoneModel | None,
              zones: list[PresenceZoneModel],
              zone_blocked: bool = False) -> VoiceSensorResult:
        normalized = normalize_voice_text(text)
        tokens = normalized.split()
        categories = cls._requested_categories(normalized)
        base_args = cls._base_args(categories)

        if zone is None and zone_blocked:
            return VoiceSensorResult(
                'Не понял, какую зону показать: подходит несколько зон. '
                'Назовите зону точнее.',
                base_args,
            )

        readings = cls._load_readings()

        if zone is not None:
            args = {
                **base_args,
                'zone_id': zone.id,
                'zone_name': zone.name,
            }
            scope = cls._readings_in_zone(zone, readings)
            if not scope:
                return VoiceSensorResult(
                    cls._no_readings_reply(zone, categories),
                    args,
                )
            selected = scope
            if categories:
                selected = [
                    reading for reading in scope
                    if reading.category in categories
                ]
            label_matches = cls._label_matches(
                selected if categories else scope,
                normalized,
                tokens,
                token_match=False,
            )
            if label_matches:
                selected = label_matches
            if not selected:
                return VoiceSensorResult(
                    cls._no_readings_reply(zone, categories),
                    args,
                )
            entries = [reading.as_dict(zone) for reading in selected]
            args['readings'] = entries
            if len(selected) == 1:
                args.update({
                    'sensor_id': selected[0].sensor_id,
                    'device_id': selected[0].device_id,
                })
            reply = (
                f'В зоне «{zone.name}»: '
                f'{cls._format_readings(selected, categories)}.'
            )
            return VoiceSensorResult(reply, args)

        candidates = readings
        if categories:
            candidates = [
                reading for reading in readings
                if reading.category in categories
            ]
        label_matches = cls._label_matches(
            candidates, normalized, tokens, token_match=False
        )
        if label_matches:
            entries = [reading.as_dict() for reading in label_matches]
            args = {**base_args, 'readings': entries}
            if len(label_matches) == 1:
                args.update({
                    'sensor_id': label_matches[0].sensor_id,
                    'device_id': label_matches[0].device_id,
                })
            reply = f'{cls._format_readings(label_matches, categories)}.'
            return VoiceSensorResult(reply, args)

        if categories:
            if not candidates:
                return VoiceSensorResult(
                    cls._no_readings_reply(None, categories),
                    base_args,
                )
            entries = [reading.as_dict() for reading in candidates]
            args = {**base_args, 'readings': entries}
            if len(candidates) == 1:
                args.update({
                    'sensor_id': candidates[0].sensor_id,
                    'device_id': candidates[0].device_id,
                })
            reply = f'{cls._format_readings(candidates, categories)}.'
            return VoiceSensorResult(reply, args)

        grouped = []
        for item in zones:
            if not item.active:
                continue
            zone_readings = cls._readings_in_zone(item, readings)
            if zone_readings:
                grouped.append((item, zone_readings))
        if grouped:
            parts = []
            entries = []
            total = 0
            for item, zone_readings in grouped:
                total += len(zone_readings)
                parts.append(
                    f'«{item.name}»: {cls._format_readings(zone_readings, categories)}'
                )
                entries.extend(reading.as_dict(item) for reading in zone_readings)
            reply = 'Датчики: ' + '; '.join(parts)
            if total > MAX_REPLY_READINGS:
                reply += f' (всего {total})'
            reply += '.'
            return VoiceSensorResult(
                reply,
                {**base_args, 'readings': entries},
            )

        if not readings:
            return VoiceSensorResult(
                cls._no_readings_reply(None, categories),
                base_args,
            )
        entries = [reading.as_dict() for reading in readings]
        args = {**base_args, 'readings': entries}
        if len(readings) == 1:
            args.update({
                'sensor_id': readings[0].sensor_id,
                'device_id': readings[0].device_id,
            })
        reply = f'{cls._format_readings(readings, categories)}.'
        return VoiceSensorResult(reply, args)
