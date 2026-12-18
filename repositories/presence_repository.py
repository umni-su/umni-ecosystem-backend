#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from sqlmodel import select, col

from database.session import read_session, write_session
from entities.camera import CameraEntity
from entities.camera_area import CameraAreaEntity
from entities.device import DeviceEntity
from entities.location import LocationEntity
from entities.presence import (
    PresenceBindingEntity,
    PresenceRuleEntity,
    PresenceZoneAliasEntity,
    PresenceZoneEntity,
)
from entities.sensor_entity import SensorEntity
from models.presence_model import (
    PresenceBindingInput,
    PresenceBindingModel,
    PresenceRuleAction,
    PresenceRuleInput,
    PresenceRuleModel,
    PresenceZoneAliasInput,
    PresenceZoneAliasModel,
    PresenceZoneInput,
    PresenceZoneModel,
)
from services.voice.camera_actions import VoiceCameraService
from services.voice.normalization import normalize_voice_text

BINDING_FIELDS = {
    'camera': 'camera_id',
    'camera_area': 'area_id',
    'sensor': 'sensor_id',
    'device': 'device_id',
}
BINDING_MODELS = {
    'camera': CameraEntity,
    'camera_area': CameraAreaEntity,
    'sensor': SensorEntity,
    'device': DeviceEntity,
}
MODE_LABELS = {
    'observe': 'наблюдение',
    'assist': 'помощь',
    'quiet': 'тишина',
}


class PresenceRepository:
    @staticmethod
    def _target_values(entity_type: str, entity_id: int) -> dict:
        values = {field: None for field in BINDING_FIELDS.values()}
        values[BINDING_FIELDS[entity_type]] = entity_id
        return values

    @staticmethod
    def _entity_info(session, entity_type: str, entity_id: int, cache: dict) -> tuple:
        key = (entity_type, entity_id)
        if key in cache:
            return cache[key]

        name = f'{entity_type} #{entity_id}'
        online = None
        value = None

        if entity_type == 'camera':
            entity = session.get(CameraEntity, entity_id)
            if entity is not None:
                name = entity.name
                online = entity.online
        elif entity_type == 'camera_area':
            entity = session.get(CameraAreaEntity, entity_id)
            if entity is not None:
                name = entity.name
                camera = session.get(CameraEntity, entity.camera_id)
                online = camera.online if camera is not None else None
        elif entity_type == 'sensor':
            entity = session.get(SensorEntity, entity_id)
            if entity is not None:
                name = entity.visible_name or entity.name or f'Датчик #{entity_id}'
                value = entity.value
                device = session.get(DeviceEntity, entity.device_id) if entity.device_id else None
                online = device.online if device is not None else None
        elif entity_type == 'device':
            entity = session.get(DeviceEntity, entity_id)
            if entity is not None:
                name = entity.title or entity.name
                online = entity.online

        cache[key] = (name, online, value)
        return cache[key]

    @classmethod
    def _binding_model(cls, session, binding: PresenceBindingEntity, cache: dict) -> PresenceBindingModel:
        entity_type = 'device'
        entity_id = 0
        for candidate, field in BINDING_FIELDS.items():
            value = getattr(binding, field)
            if value is not None:
                entity_type = candidate
                entity_id = value
                break

        entity_name, online, entity_value = cls._entity_info(session, entity_type, entity_id, cache)
        return PresenceBindingModel(
            id=binding.id,
            zone_id=binding.zone_id,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            entity_online=online,
            entity_value=entity_value,
            role=binding.role,
            active=binding.active,
            settings=binding.settings or {},
            created=binding.created,
            updated=binding.updated,
        )

    @staticmethod
    def _rule_model(rule: PresenceRuleEntity) -> PresenceRuleModel:
        return PresenceRuleModel(
            id=rule.id,
            zone_id=rule.zone_id,
            name=rule.name,
            trigger=rule.trigger,
            conditions=rule.conditions or {},
            actions=[PresenceRuleAction.model_validate(action) for action in (rule.actions or [])],
            enabled=rule.enabled,
            created=rule.created,
            updated=rule.updated,
        )

    @staticmethod
    def _alias_model(alias: PresenceZoneAliasEntity) -> PresenceZoneAliasModel:
        return PresenceZoneAliasModel(
            id=alias.id,
            zone_id=alias.zone_id,
            alias=alias.alias,
            normalized=alias.normalized,
            is_builtin=alias.is_builtin,
            created=alias.created,
            updated=alias.updated,
        )

    @classmethod
    def _zone_model(cls, session, zone: PresenceZoneEntity) -> PresenceZoneModel:
        cache = {}
        bindings = sorted(zone.bindings or [], key=lambda item: item.id)
        rules = sorted(zone.rules or [], key=lambda item: item.id)
        aliases = sorted(zone.aliases or [], key=lambda item: item.alias.lower())
        return PresenceZoneModel(
            id=zone.id,
            name=zone.name,
            description=zone.description,
            location_id=zone.location_id,
            mode=zone.mode,
            active=zone.active,
            options=zone.options or {},
            bindings=[cls._binding_model(session, binding, cache) for binding in bindings],
            rules=[cls._rule_model(rule) for rule in rules],
            aliases=[cls._alias_model(alias) for alias in aliases],
            created=zone.created,
            updated=zone.updated,
        )

    @staticmethod
    def _validate_location(session, location_id: int | None) -> None:
        if location_id is not None and session.get(LocationEntity, location_id) is None:
            raise ValueError('Location not found')

    @classmethod
    def _validate_binding(cls, session, model: PresenceBindingInput) -> dict:
        entity_cls = BINDING_MODELS[model.entity_type]
        if session.get(entity_cls, model.entity_id) is None:
            raise ValueError(f'{model.entity_type} not found')
        return cls._target_values(model.entity_type, model.entity_id)

    @classmethod
    def get_zones(cls) -> list[PresenceZoneModel]:
        with read_session() as session:
            zones = session.exec(
                select(PresenceZoneEntity).order_by(col(PresenceZoneEntity.name).asc())
            ).all()
            return [cls._zone_model(session, zone) for zone in zones]

    @classmethod
    def get_zone(cls, zone_id: int) -> PresenceZoneModel | None:
        with read_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            return cls._zone_model(session, zone) if zone is not None else None

    @classmethod
    def create_zone(cls, model: PresenceZoneInput) -> PresenceZoneModel:
        with write_session() as session:
            cls._validate_location(session, model.location_id)
            zone = PresenceZoneEntity(
                name=model.name,
                description=model.description,
                location_id=model.location_id,
                mode=model.mode,
                active=model.active,
                options=model.options or {},
            )
            session.add(zone)
            session.flush()
            zone_id = zone.id
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def update_zone(cls, zone_id: int, model: PresenceZoneInput) -> PresenceZoneModel:
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            cls._validate_location(session, model.location_id)
            zone.name = model.name
            zone.description = model.description
            zone.location_id = model.location_id
            zone.mode = model.mode
            zone.active = model.active
            zone.options = model.options or {}
            session.add(zone)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def delete_zone(cls, zone_id: int) -> bool:
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                return False
            session.delete(zone)
            session.flush()
            return True

    @classmethod
    def set_zone_mode(cls, zone_id: int, mode: str) -> PresenceZoneModel:
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            zone.mode = mode
            session.add(zone)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def add_binding(cls, zone_id: int, model: PresenceBindingInput) -> PresenceZoneModel:
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            targets = cls._validate_binding(session, model)
            target_field = BINDING_FIELDS[model.entity_type]
            duplicate = session.exec(
                select(PresenceBindingEntity).where(
                    PresenceBindingEntity.zone_id == zone_id,
                    PresenceBindingEntity.role == model.role,
                    col(getattr(PresenceBindingEntity, target_field)) == model.entity_id,
                )
            ).first()
            if duplicate is not None:
                raise ValueError('Binding already exists')
            binding = PresenceBindingEntity(
                zone_id=zone_id,
                role=model.role,
                active=model.active,
                settings=model.settings or {},
                **targets,
            )
            session.add(binding)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def update_binding(cls, zone_id: int, binding_id: int, model: PresenceBindingInput) -> PresenceZoneModel:
        with write_session() as session:
            binding = session.get(PresenceBindingEntity, binding_id)
            if binding is None or binding.zone_id != zone_id:
                raise LookupError('Binding not found')
            targets = cls._validate_binding(session, model)
            target_field = BINDING_FIELDS[model.entity_type]
            duplicate = session.exec(
                select(PresenceBindingEntity).where(
                    PresenceBindingEntity.zone_id == zone_id,
                    PresenceBindingEntity.id != binding_id,
                    PresenceBindingEntity.role == model.role,
                    col(getattr(PresenceBindingEntity, target_field)) == model.entity_id,
                )
            ).first()
            if duplicate is not None:
                raise ValueError('Binding already exists')
            for field in BINDING_FIELDS.values():
                setattr(binding, field, None)
            for field, value in targets.items():
                setattr(binding, field, value)
            binding.role = model.role
            binding.active = model.active
            binding.settings = model.settings or {}
            session.add(binding)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def delete_binding(cls, zone_id: int, binding_id: int) -> PresenceZoneModel:
        with write_session() as session:
            binding = session.get(PresenceBindingEntity, binding_id)
            if binding is None or binding.zone_id != zone_id:
                raise LookupError('Binding not found')
            session.delete(binding)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def add_rule(cls, zone_id: int, model: PresenceRuleInput) -> PresenceZoneModel:
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            rule = PresenceRuleEntity(
                zone_id=zone_id,
                name=model.name,
                trigger=model.trigger,
                conditions=model.conditions or {},
                actions=[action.model_dump() for action in model.actions],
                enabled=model.enabled,
            )
            session.add(rule)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def update_rule(cls, zone_id: int, rule_id: int, model: PresenceRuleInput) -> PresenceZoneModel:
        with write_session() as session:
            rule = session.get(PresenceRuleEntity, rule_id)
            if rule is None or rule.zone_id != zone_id:
                raise LookupError('Rule not found')
            rule.name = model.name
            rule.trigger = model.trigger
            rule.conditions = model.conditions or {}
            rule.actions = [action.model_dump() for action in model.actions]
            rule.enabled = model.enabled
            session.add(rule)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def delete_rule(cls, zone_id: int, rule_id: int) -> PresenceZoneModel:
        with write_session() as session:
            rule = session.get(PresenceRuleEntity, rule_id)
            if rule is None or rule.zone_id != zone_id:
                raise LookupError('Rule not found')
            session.delete(rule)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @staticmethod
    def _validate_alias(session, zone_id: int, normalized: str,
                        exclude_alias_id: int | None = None) -> None:
        if not normalized:
            raise ValueError('Alias must contain letters or digits')
        alias_query = select(PresenceZoneAliasEntity).where(
            PresenceZoneAliasEntity.zone_id == zone_id,
            PresenceZoneAliasEntity.normalized == normalized,
        )
        if exclude_alias_id is not None:
            alias_query = alias_query.where(PresenceZoneAliasEntity.id != exclude_alias_id)
        if session.exec(alias_query).first() is not None:
            raise ValueError('Alias already exists')
        other_alias = session.exec(
            select(PresenceZoneAliasEntity).where(
                PresenceZoneAliasEntity.zone_id != zone_id,
                PresenceZoneAliasEntity.normalized == normalized,
            )
        ).first()
        if other_alias is not None:
            raise ValueError('Alias is already used by another zone')
        other_zones = session.exec(
            select(PresenceZoneEntity).where(PresenceZoneEntity.id != zone_id)
        ).all()
        if any(normalize_voice_text(zone.name) == normalized for zone in other_zones):
            raise ValueError('Alias is already used as another zone name')

    @classmethod
    def get_aliases(cls, zone_id: int) -> list[PresenceZoneAliasModel]:
        with read_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            aliases = sorted(zone.aliases or [], key=lambda item: item.alias.lower())
            return [cls._alias_model(alias) for alias in aliases]

    @classmethod
    def add_alias(cls, zone_id: int, model: PresenceZoneAliasInput) -> PresenceZoneModel:
        normalized = normalize_voice_text(model.alias)
        with write_session() as session:
            zone = session.get(PresenceZoneEntity, zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            cls._validate_alias(session, zone_id, normalized)
            alias = PresenceZoneAliasEntity(
                zone_id=zone_id,
                alias=model.alias,
                normalized=normalized,
                is_builtin=False,
            )
            session.add(alias)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def update_alias(cls, zone_id: int, alias_id: int,
                     model: PresenceZoneAliasInput) -> PresenceZoneModel:
        normalized = normalize_voice_text(model.alias)
        with write_session() as session:
            alias = session.get(PresenceZoneAliasEntity, alias_id)
            if alias is None or alias.zone_id != zone_id:
                raise LookupError('Alias not found')
            cls._validate_alias(session, zone_id, normalized, exclude_alias_id=alias_id)
            alias.alias = model.alias
            alias.normalized = normalized
            session.add(alias)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def delete_alias(cls, zone_id: int, alias_id: int) -> PresenceZoneModel:
        with write_session() as session:
            alias = session.get(PresenceZoneAliasEntity, alias_id)
            if alias is None or alias.zone_id != zone_id:
                raise LookupError('Alias not found')
            session.delete(alias)
            session.flush()
            session.expire_all()
            return cls._zone_model(session, session.get(PresenceZoneEntity, zone_id))

    @classmethod
    def _summary_zone(cls, zone: PresenceZoneModel) -> str:
        text = f"«{zone.name}»: режим «{MODE_LABELS.get(zone.mode, zone.mode)}»"
        active_bindings = [binding for binding in zone.bindings if binding.active]
        cameras = [b for b in active_bindings if b.entity_type in ('camera', 'camera_area')]
        sensors = [b for b in active_bindings if b.entity_type == 'sensor']
        devices = [b for b in active_bindings if b.entity_type == 'device']

        if active_bindings:
            if cameras:
                online = sum(1 for binding in cameras if binding.entity_online)
                text += f", камер {len(cameras)} (на связи {online})"
            if sensors:
                text += f", датчиков {len(sensors)}"
                values = [
                    f'{binding.entity_name}: {binding.entity_value}'
                    for binding in sensors
                    if binding.entity_value is not None
                ]
                if values:
                    text += f" ({'; '.join(values[:3])})"
            if devices:
                online = sum(1 for binding in devices if binding.entity_online)
                text += f", устройств {len(devices)} (на связи {online})"
        else:
            text += ', компоненты не добавлены'

        if zone.rules:
            active_rules = sum(1 for rule in zone.rules if rule.enabled)
            text += f', правил {len(zone.rules)} (активных {active_rules})'
        else:
            text += ', правил нет'
        text += VoiceCameraService.zone_summary_suffix(zone)
        return text

    @classmethod
    def summary(cls, zone_id: int | None = None) -> str:
        if zone_id is not None:
            zone = cls.get_zone(zone_id)
            if zone is None:
                raise LookupError('Zone not found')
            return cls._summary_zone(zone)

        zones = [zone for zone in cls.get_zones() if zone.active]
        if not zones:
            return 'Нет активных зон присутствия.'
        return '; '.join(cls._summary_zone(zone) for zone in zones)
