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

from sqlmodel import col, select, update

from database.session import read_session, write_session
from entities.camera import CameraEntity
from entities.camera_area import CameraAreaEntity
from entities.enums.camera_record_type_enum import CameraRecordTypeEnum
from models.presence_model import PresenceZoneModel
from models.voice_model import VoiceStep
from repositories.presence_repository import MODE_LABELS, PresenceRepository
from services.voice.device_actions import VoiceDeviceService

CAMERA_RECORD_MODES = {
    'off': CameraRecordTypeEnum.NONE.value,
    'video': CameraRecordTypeEnum.VIDEO.value,
    'detection': CameraRecordTypeEnum.DETECTION_VIDEO.value,
}
CAMERA_RECORD_LABELS = {
    'off': 'запись выключена',
    'video': 'непрерывная запись',
    'detection': 'запись по движению',
}


class VoiceStepRunner:
    """Исполняет шаги пользовательского интента: устройства, запись камер, режим зоны.

    scope=zone берёт зону из фразы, scope=house — все активные зоны.
    Если у шага device.set задан sensor_id, действует только этот сенсор.
    """

    @classmethod
    def run(cls, steps: list[VoiceStep], zone: PresenceZoneModel | None,
            zones: list[PresenceZoneModel], execute: bool) -> tuple[str, dict, bool]:
        if zone is None and any(step.scope == 'zone' and step.sensor_id is None for step in steps):
            reply = 'Не понял, для какой зоны. Назовите зону, например: «… в зале».'
            return reply, {'needs_zone': True}, False

        replies = []
        executed = False
        for step in steps:
            scope = [] if step.sensor_id is not None else cls._scope(step, zone, zones)
            reply, done = HANDLERS[step.type](step, scope, execute)
            replies.append(reply)
            executed = executed or done

        reply = ' '.join(replies)
        if not execute:
            reply = f'Сделаю так: {reply}'
        args = {
            'zone_id': zone.id if zone is not None else None,
            'steps': [step.model_dump() for step in steps],
        }
        return reply, args, executed

    @staticmethod
    def _scope(step: VoiceStep, zone: PresenceZoneModel | None,
               zones: list[PresenceZoneModel]) -> list[PresenceZoneModel]:
        if step.scope == 'house':
            return [item for item in zones if item.active]
        return [zone]

    @staticmethod
    def _device_set(step: VoiceStep, zones: list[PresenceZoneModel],
                    execute: bool) -> tuple[str, bool]:
        targets = VoiceDeviceService._load_targets()
        if step.sensor_id is not None:
            selected = [target for target in targets if target.sensor_id == step.sensor_id]
            if not selected:
                return 'Сенсор не найден или не управляется.', False
        else:
            found = {}
            for zone in zones:
                for target in VoiceDeviceService._targets_in_zone(zone, targets):
                    found[target.sensor_id] = target
            selected = list(found.values())
            if not selected:
                return 'Управляемых устройств в зоне нет.', False
        is_on = step.value == 'on'
        action = 'turn_on' if is_on else 'turn_off'
        result = VoiceDeviceService._act_on_targets(
            selected, None, is_on, execute, {}, action
        )
        return result.reply, result.executed

    @classmethod
    def _camera_ids(cls, zones: list[PresenceZoneModel]) -> set[int]:
        ids = set()
        area_ids = []
        for zone in zones:
            for binding in zone.bindings or []:
                if not binding.active:
                    continue
                if binding.entity_type == 'camera':
                    ids.add(binding.entity_id)
                elif binding.entity_type == 'camera_area':
                    area_ids.append(binding.entity_id)
        if area_ids:
            with read_session() as session:
                ids.update(session.exec(
                    select(CameraAreaEntity.camera_id)
                    .where(col(CameraAreaEntity.id).in_(area_ids))
                ).all())
        return ids

    @classmethod
    def _camera_record(cls, step: VoiceStep, zones: list[PresenceZoneModel],
                       execute: bool) -> tuple[str, bool]:
        camera_ids = cls._camera_ids(zones)
        if not camera_ids:
            return 'Камер в зоне нет.', False
        if execute:
            with write_session() as session:
                session.execute(
                    update(CameraEntity)
                    .where(col(CameraEntity.id).in_(camera_ids))
                    .values(record_mode=CAMERA_RECORD_MODES[step.value])
                )
        return f'Камеры ({len(camera_ids)}): {CAMERA_RECORD_LABELS[step.value]}.', execute

    @staticmethod
    def _presence_mode(step: VoiceStep, zones: list[PresenceZoneModel],
                       execute: bool) -> tuple[str, bool]:
        if not zones:
            return 'Зон для переключения нет.', False
        if execute:
            for zone in zones:
                PresenceRepository.set_zone_mode(zone.id, step.value)
        names = ', '.join(f'«{zone.name}»' for zone in zones)
        return f'Режим «{MODE_LABELS[step.value]}» в {names}.', execute


HANDLERS = {
    'device.set': VoiceStepRunner._device_set,
    'camera.record': VoiceStepRunner._camera_record,
    'presence.mode': VoiceStepRunner._presence_mode,
}
