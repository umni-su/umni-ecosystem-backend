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

from sqlmodel import col, select

from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from database.session import read_session
from entities.device import DeviceEntity
from entities.sensor_entity import SensorEntity
from models.presence_model import PresenceZoneModel
from services.voice.normalization import normalize_voice_text

CONTROL_TYPES = {
    DeviceSensorTypeEnum.SWITCH,
    DeviceSensorTypeEnum.LIGHT,
    DeviceSensorTypeEnum.FAN,
}
CONTROL_TYPE_VALUES = tuple(item.value for item in CONTROL_TYPES)

KIND_KEYWORDS = {
    'light': ('свет', 'ламп', 'освещ', 'люстр', 'подсвет', 'гирлянд', 'бра', 'led'),
    'fan': ('вентил', 'вытяжк'),
    'switch': ('реле', 'розетк', 'выход', 'питани', 'выключател'),
}

STATE_ON_QUERIES = (
    'что включено',
    'что сейчас включено',
    'какие включены',
    'какие устройства включены',
    'покажи что включено',
    'что работает',
    'какие устройства работают',
)
STATE_OFF_QUERIES = (
    'что выключено',
    'что сейчас выключено',
    'какие выключены',
    'какие устройства выключены',
    'покажи что выключено',
    'что не работает',
)
ALL_WORDS = {'все', 'всю', 'весь', 'вся'}
MAX_REPLY_STATES = 12


def parse_device_state(value: Any) -> bool | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text or text in ('none', 'null'):
        return None
    if text in ('1', 'true', 'on', 'yes', 'вкл', 'включено'):
        return True
    if text in ('0', 'false', 'off', 'no', 'выкл', 'выключено'):
        return False
    try:
        return float(text) != 0
    except ValueError:
        return None


@dataclass(frozen=True)
class VoiceDeviceTarget:
    sensor_id: int
    sensor_name: str
    sensor_identifier: str | None
    device_id: int
    device_name: str
    online: bool
    value: str | None
    kind: str
    labels: tuple[str, ...]

    @property
    def state(self) -> bool | None:
        return parse_device_state(self.value)

    def display_name(self) -> str:
        sensor_norm = normalize_voice_text(self.sensor_name)
        device_norm = normalize_voice_text(self.device_name)
        if not self.device_name or device_norm in sensor_norm:
            return self.sensor_name
        return f'{self.sensor_name} ({self.device_name})'

    def as_dict(self) -> dict[str, Any]:
        return {
            'sensor_id': self.sensor_id,
            'sensor_name': self.sensor_name,
            'sensor_identifier': self.sensor_identifier,
            'device_id': self.device_id,
            'device_name': self.device_name,
            'online': self.online,
            'value': self.value,
            'state': self.state,
            'kind': self.kind,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'VoiceDeviceTarget':
        return cls(
            sensor_id=int(data['sensor_id']),
            sensor_name=str(data.get('sensor_name') or ''),
            sensor_identifier=data.get('sensor_identifier'),
            device_id=int(data['device_id']),
            device_name=str(data.get('device_name') or ''),
            online=bool(data.get('online')),
            value=data.get('value'),
            kind=str(data.get('kind') or 'switch'),
            labels=(),
        )


@dataclass
class VoiceDeviceResult:
    reply: str
    args: dict[str, Any]
    action: str = 'none'
    executed: bool = False


class VoiceDeviceService:
    """Голосовые интенты состояния и включения/выключения устройств."""

    @classmethod
    def _load_targets(cls) -> list[VoiceDeviceTarget]:
        with read_session() as session:
            devices = {
                device.id: device
                for device in session.exec(select(DeviceEntity)).all()
            }
            sensors = session.exec(
                select(SensorEntity)
                .where(SensorEntity.active == True)
                .where(col(SensorEntity.type).in_(CONTROL_TYPE_VALUES))
            ).all()
            targets = []
            for sensor in sensors:
                device = devices.get(sensor.device_id)
                try:
                    stype = DeviceSensorTypeEnum(sensor.type)
                except (TypeError, ValueError):
                    continue
                if device is None or stype not in CONTROL_TYPES:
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
                if sensor.name and '(' in sensor.name:
                    raw_labels.append(sensor.name.split('(', 1)[0])
                labels = {
                    normalize_voice_text(label)
                    for label in raw_labels
                    if label
                }
                targets.append(VoiceDeviceTarget(
                    sensor_id=sensor.id,
                    sensor_name=sensor_name,
                    sensor_identifier=sensor.identifier,
                    device_id=device.id,
                    device_name=device_name,
                    online=bool(device.online),
                    value=str(sensor.value) if sensor.value is not None else None,
                    kind=cls._classify_kind(sensor, device, stype),
                    labels=tuple(sorted(
                        (label for label in labels if len(label) >= 3),
                        key=len,
                        reverse=True,
                    )),
                ))
            return targets

    @staticmethod
    def _classify_kind(sensor, device, stype) -> str:
        if stype == DeviceSensorTypeEnum.LIGHT:
            return 'light'
        if stype == DeviceSensorTypeEnum.FAN:
            return 'fan'
        haystack = normalize_voice_text(' '.join(str(item) for item in (
            sensor.visible_name,
            sensor.name,
            sensor.identifier,
            sensor.capability,
            device.title,
            device.name,
        ) if item))
        if any(word in haystack for word in (
            'light', 'led', 'lamp', 'ламп', 'свет', 'люстр',
            'подсвет', 'гирлянд', 'gu10', 'e27', 'gx53', 'sirius', 'rgb',
        )):
            return 'light'
        if any(word in haystack for word in ('fan', 'вентил', 'вытяжк')):
            return 'fan'
        return 'switch'

    @staticmethod
    def _targets_in_zone(zone: PresenceZoneModel,
                         targets: list[VoiceDeviceTarget]) -> list[VoiceDeviceTarget]:
        ids = set()
        for binding in zone.bindings or []:
            if not binding.active:
                continue
            if binding.entity_type == 'sensor':
                ids.add(binding.entity_id)
            elif binding.entity_type == 'device':
                ids.update(
                    target.sensor_id
                    for target in targets
                    if target.device_id == binding.entity_id
                )
        return [target for target in targets if target.sensor_id in ids]

    @staticmethod
    def _common_prefix(left: str, right: str) -> int:
        common = 0
        for left_char, right_char in zip(left, right):
            if left_char != right_char:
                break
            common += 1
        return common

    @classmethod
    def _label_matches(cls, targets: list[VoiceDeviceTarget],
                       normalized: str, tokens: list[str]) -> list[VoiceDeviceTarget]:
        scored = []
        for target in targets:
            best = 0
            for label in target.labels:
                if label in normalized:
                    best = max(best, 100 + len(label) * 10)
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
                scored.append((best, target))
        if not scored:
            return []
        top = max(score for score, _target in scored)
        return [target for score, target in scored if score == top]

    @staticmethod
    def _requested_kinds(normalized: str) -> set[str]:
        return {
            kind
            for kind, keywords in KIND_KEYWORDS.items()
            if any(keyword in normalized for keyword in keywords)
        }

    @classmethod
    def _select_targets(cls, targets: list[VoiceDeviceTarget],
                        normalized: str, tokens: list[str]) -> tuple[list[VoiceDeviceTarget], str]:
        label_matches = cls._label_matches(targets, normalized, tokens)
        if label_matches:
            return label_matches, 'label'
        kinds = cls._requested_kinds(normalized)
        if kinds:
            return [target for target in targets if target.kind in kinds], 'kind'
        return [], 'none'

    @staticmethod
    def _has_all(tokens: list[str]) -> bool:
        return bool(ALL_WORDS.intersection(tokens))

    @staticmethod
    def _state_filter(normalized: str) -> bool | None:
        if any(phrase in normalized for phrase in STATE_OFF_QUERIES):
            return False
        if any(phrase in normalized for phrase in STATE_ON_QUERIES):
            return True
        return None

    @staticmethod
    def _filter_name(filter_state: bool | None) -> str | None:
        if filter_state is True:
            return 'on'
        if filter_state is False:
            return 'off'
        return None

    @classmethod
    def _state_entry(cls, target: VoiceDeviceTarget) -> dict[str, Any]:
        return {
            **target.as_dict(),
            'display_name': target.display_name(),
        }

    @staticmethod
    def _entry_status(entry: dict[str, Any]) -> str:
        state = entry.get('state')
        if state is True:
            return 'включено'
        if state is False:
            return 'выключено'
        return 'нет данных'

    @classmethod
    def _entry_text(cls, entry: dict[str, Any]) -> str:
        return f'{entry["display_name"]} — {cls._entry_status(entry)}'

    @classmethod
    def _filter_entries(cls, entries: list[dict[str, Any]],
                        filter_state: bool | None) -> list[dict[str, Any]]:
        if filter_state is None:
            return entries
        return [entry for entry in entries if entry.get('state') is filter_state]

    @classmethod
    def _format_entries(cls, entries: list[dict[str, Any]]) -> str:
        lines = [cls._entry_text(entry) for entry in entries[:MAX_REPLY_STATES]]
        suffix = ''
        if len(entries) > MAX_REPLY_STATES:
            suffix = f'; и ещё {len(entries) - MAX_REPLY_STATES}'
        return '; '.join(lines) + suffix

    @classmethod
    def _empty_state_reply(cls, prefix: str, filter_state: bool | None) -> str:
        if filter_state is True:
            return f'{prefix}нет включённых устройств.'
        if filter_state is False:
            return f'{prefix}нет выключенных устройств.'
        return f'{prefix}нет управляемых устройств.'

    @classmethod
    def state(cls, text: str, zone: PresenceZoneModel | None,
              zones: list[PresenceZoneModel],
              zone_blocked: bool = False) -> VoiceDeviceResult:
        normalized = normalize_voice_text(text)
        tokens = normalized.split()
        filter_state = cls._state_filter(normalized)
        base_args = {
            'filter': cls._filter_name(filter_state),
            'zone_id': None,
            'states': [],
        }
        if zone is None and zone_blocked:
            return VoiceDeviceResult(
                'Не понял, какую зону показать: подходит несколько зон. '
                'Назовите зону точнее.',
                base_args,
                action='state',
            )
        targets = cls._load_targets()
        base_args = {'filter': cls._filter_name(filter_state), 'zone_id': None}

        if zone is not None:
            scope = cls._targets_in_zone(zone, targets)
            args = {**base_args, 'zone_id': zone.id, 'zone_name': zone.name}
            if not scope:
                return VoiceDeviceResult(
                    cls._empty_state_reply(f'В зоне «{zone.name}» ', filter_state),
                    {**args, 'states': []},
                    action='state',
                )
            selected, source = cls._select_targets(scope, normalized, tokens)
            if source == 'none':
                selected = scope
            elif not selected:
                if len(scope) == 1:
                    selected = scope
                else:
                    if filter_state is not None:
                        reply = cls._empty_state_reply(f'В зоне «{zone.name}» ', filter_state)
                    else:
                        reply = f'В зоне «{zone.name}» не нашёл подходящих устройств.'
                    return VoiceDeviceResult(reply, {**args, 'states': []}, action='state')
            entries = [cls._state_entry(target) for target in selected]
            entries = cls._filter_entries(entries, filter_state)
            for entry in entries:
                entry['zone_id'] = zone.id
                entry['zone_name'] = zone.name
            if not entries:
                reply = cls._empty_state_reply(f'В зоне «{zone.name}» ', filter_state)
            else:
                reply = f'В зоне «{zone.name}»: {cls._format_entries(entries)}.'
            return VoiceDeviceResult(reply, {**args, 'states': entries}, action='state')

        selected, source = cls._select_targets(targets, normalized, tokens)
        if selected:
            entries = cls._filter_entries(
                [cls._state_entry(target) for target in selected],
                filter_state,
            )
            args = {**base_args, 'states': entries}
            if len(selected) == 1:
                args.update({
                    'sensor_id': selected[0].sensor_id,
                    'device_id': selected[0].device_id,
                })
            if not entries:
                reply = cls._empty_state_reply('', filter_state)
            else:
                reply = cls._format_entries(entries) + '.'
            return VoiceDeviceResult(reply, args, action='state')

        if source in ('label', 'kind'):
            reply = (
                cls._empty_state_reply('', filter_state)
                if filter_state is not None
                else 'Не нашёл подходящих управляемых устройств.'
            )
            return VoiceDeviceResult(reply, {**base_args, 'states': []}, action='state')

        grouped = []
        for item in zones:
            if not item.active:
                continue
            zone_targets = cls._targets_in_zone(item, targets)
            if not zone_targets:
                continue
            raw_entries = [cls._state_entry(target) for target in zone_targets]
            raw_entries = cls._filter_entries(raw_entries, filter_state)
            if raw_entries:
                for entry in raw_entries:
                    entry['zone_id'] = item.id
                    entry['zone_name'] = item.name
                grouped.append((item, raw_entries))

        if not any(cls._targets_in_zone(item, targets)
                   for item in zones if item.active):
            entries = cls._filter_entries(
                [cls._state_entry(target) for target in targets],
                filter_state,
            )
            if not entries:
                reply = cls._empty_state_reply('', filter_state)
            else:
                reply = cls._format_entries(entries) + '.'
            args = {**base_args, 'states': entries}
            if len(targets) == 1:
                args.update({
                    'sensor_id': targets[0].sensor_id,
                    'device_id': targets[0].device_id,
                })
            return VoiceDeviceResult(reply, args, action='state')

        if not grouped:
            return VoiceDeviceResult(
                cls._empty_state_reply('В активных зонах ', filter_state),
                {**base_args, 'states': []},
                action='state',
            )

        states = [entry for _zone, entries in grouped for entry in entries]
        parts = [
            f'«{item.name}»: {cls._format_entries(entries)}'
            for item, entries in grouped
        ]
        total = sum(len(entries) for _item, entries in grouped)
        reply = 'В активных зонах: ' + '; '.join(parts)
        if total > MAX_REPLY_STATES:
            reply += f' (всего {total})'
        reply += '.'
        return VoiceDeviceResult(
            reply,
            {**base_args, 'states': states},
            action='state',
        )

    @classmethod
    def set_state(cls, text: str, zone: PresenceZoneModel | None,
                  value: bool, execute: bool = False,
                  zone_blocked: bool = False) -> VoiceDeviceResult:
        normalized = normalize_voice_text(text)
        tokens = normalized.split()
        action = 'turn_on' if value else 'turn_off'
        base_args = {'zone_id': None, 'zone_name': None, 'state': value, 'targets': []}
        if zone is None and zone_blocked:
            return VoiceDeviceResult(
                'Не понял, какую зону выбрать: подходит несколько зон. '
                'Назовите зону точнее.',
                base_args,
                action='needs_zone',
            )
        targets = cls._load_targets()
        verb_future = 'включить' if value else 'выключить'

        if zone is not None:
            scope = cls._targets_in_zone(zone, targets)
            base_args = {
                'zone_id': zone.id,
                'zone_name': zone.name,
                'state': value,
            }
            if not scope:
                return VoiceDeviceResult(
                    f'В зоне «{zone.name}» нет управляемых устройств.',
                    {**base_args, 'targets': []},
                    action='device_not_found',
                )
            if len(scope) == 1:
                selected = scope
            else:
                selected, source = cls._select_targets(scope, normalized, tokens)
                if source == 'none':
                    if cls._has_all(tokens):
                        selected = scope
                    else:
                        names = ', '.join(
                            f'«{target.sensor_name}»' for target in scope[:6]
                        )
                        return VoiceDeviceResult(
                            f'В зоне «{zone.name}» несколько устройств: {names}. '
                            f'Уточните, что {verb_future}.',
                            {
                                **base_args,
                                'targets': [],
                                'candidates': [target.as_dict() for target in scope],
                            },
                            action='needs_target',
                        )
                elif not selected:
                    return VoiceDeviceResult(
                        f'В зоне «{zone.name}» не нашёл подходящее устройство.',
                        {**base_args, 'targets': []},
                        action='device_not_found',
                    )
                elif source == 'label' and len(selected) > 1 and not cls._has_all(tokens):
                    names = ', '.join(
                        f'«{target.sensor_name}»' for target in selected[:6]
                    )
                    return VoiceDeviceResult(
                        f'В зоне «{zone.name}» подходят несколько устройств: {names}. '
                        f'Уточните, что {verb_future}.',
                        {
                            **base_args,
                            'targets': [],
                            'candidates': [target.as_dict() for target in selected],
                        },
                        action='needs_target',
                    )
        else:
            base_args = {'zone_id': None, 'zone_name': None, 'state': value}
            if not targets:
                return VoiceDeviceResult(
                    'Управляемых устройств нет.',
                    {**base_args, 'targets': []},
                    action='device_not_found',
                )
            selected, source = cls._select_targets(targets, normalized, tokens)
            if not selected:
                if source == 'kind':
                    return VoiceDeviceResult(
                        f'Не нашёл устройство, которое можно {verb_future}.',
                        {**base_args, 'targets': []},
                        action='device_not_found',
                    )
                return VoiceDeviceResult(
                    'Не понял, в какой зоне или у какого устройства выполнить команду. '
                    'Назовите зону или устройство, например: «выключи в зале».',
                    {**base_args, 'targets': []},
                    action='needs_zone',
                )
            if source == 'label' and len(selected) > 1 and not cls._has_all(tokens):
                names = ', '.join(
                    f'«{target.sensor_name}»' for target in selected[:6]
                )
                return VoiceDeviceResult(
                    f'Подходят несколько устройств: {names}. Уточните, что {verb_future}.',
                    {
                        **base_args,
                        'targets': [],
                        'candidates': [target.as_dict() for target in selected],
                    },
                    action='needs_target',
                )

        return cls._act_on_targets(selected, zone, value, execute, base_args, action)

    @classmethod
    def _act_on_targets(cls, selected: list[VoiceDeviceTarget],
                        zone: PresenceZoneModel | None, value: bool,
                        execute: bool, base_args: dict[str, Any],
                        action: str) -> VoiceDeviceResult:
        args = {**base_args, 'targets': [target.as_dict() for target in selected]}
        if len(selected) == 1:
            args.update({
                'sensor_id': selected[0].sensor_id,
                'device_id': selected[0].device_id,
            })
        names = '; '.join(target.display_name() for target in selected)
        zone_prefix = f'В зоне «{zone.name}» ' if zone is not None else ''

        if not execute:
            if zone is not None:
                reply = f'{zone_prefix}будет {"включено" if value else "выключено"}: {names}.'
            else:
                reply = f'Будет {"включено" if value else "выключено"}: {names}.'
            return VoiceDeviceResult(reply, args, action=action, executed=False)

        results = []
        for target in selected:
            try:
                from classes.devices.device_manager import device_manager
                if value:
                    ok = bool(device_manager.turn_on(target.sensor_id))
                else:
                    ok = bool(device_manager.turn_off(target.sensor_id))
            except Exception:
                ok = False
            if ok:
                try:
                    from classes.devices.device_registry import device_registry
                    device_registry.update_sensor_value(target.sensor_id, value)
                except Exception:
                    pass
            results.append({
                'sensor_id': target.sensor_id,
                'device_id': target.device_id,
                'ok': ok,
                'state': value,
            })
        args['results'] = results

        succeeded = [target for target, item in zip(selected, results) if item['ok']]
        failed = [target for target, item in zip(selected, results) if not item['ok']]
        if failed:
            parts = []
            if succeeded:
                done_names = '; '.join(target.display_name() for target in succeeded)
                done_verb = 'Включено' if value else 'Выключено'
                if zone is not None:
                    parts.append(
                        f'{zone_prefix}{done_verb.lower()}: {done_names}'
                    )
                else:
                    parts.append(f'{done_verb}: {done_names}')
            fail_names = '; '.join(target.display_name() for target in failed)
            fail_verb = 'включить' if value else 'выключить'
            if zone is not None and not succeeded:
                parts.append(f'{zone_prefix}не удалось {fail_verb}: {fail_names}')
            elif zone is not None:
                parts.append(f'Не удалось {fail_verb}: {fail_names}')
            else:
                parts.append(f'Не удалось {fail_verb}: {fail_names}')
            reply = '. '.join(parts) + ' (интеграция не подтвердила команду).'
            return VoiceDeviceResult(reply, args, action='device_error', executed=False)

        done_verb = 'Включено' if value else 'Выключено'
        if zone is not None:
            reply = f'{zone_prefix}{done_verb.lower()}: {names}.'
        else:
            reply = f'{done_verb}: {names}.'
        return VoiceDeviceResult(reply, args, action=action, executed=True)
