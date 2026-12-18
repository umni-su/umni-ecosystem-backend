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
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import select

from database.session import read_session
from entities.camera import CameraEntity
from entities.camera_area import CameraAreaEntity
from entities.camera_event import CameraEventEntity
from models.presence_model import PresenceZoneModel
from services.cameras.enums.roi_enum import ROIEventType
from services.voice.normalization import normalize_voice_text

MOTION_START = ROIEventType.MOTION_START.value
MOTION_ACTIONS = (ROIEventType.MOTION_START.value, ROIEventType.MOTION_END.value)
MOTION_QUERY_WORDS = ('движен', 'активност', 'событ', 'кто', 'кадр')
ACTIVE_MOTION_MAX_AGE = timedelta(minutes=10)


@dataclass
class VoiceCameraResult:
    reply: str
    args: dict[str, Any]
    action: str = 'state'
    executed: bool = False


class VoiceCameraService:
    """Голосовой интент состояния камер и событий движения (read-only)."""

    @classmethod
    def _load_camera_data(cls) -> tuple[dict[int, dict], dict[int, dict]]:
        with read_session() as session:
            cameras = session.exec(select(CameraEntity)).all()
            areas = session.exec(select(CameraAreaEntity)).all()
        cameras_by_id = {
            camera.id: {
                'camera_id': camera.id,
                'camera_name': camera.name,
                'online': bool(camera.online),
                'active': bool(camera.active),
                'areas': [],
            }
            for camera in cameras
        }
        areas_by_id = {}
        for area in areas:
            item = {
                'area_id': area.id,
                'camera_id': area.camera_id,
                'area_name': area.name or f'Зона #{area.id}',
                'active': bool(area.active),
            }
            areas_by_id[area.id] = item
            camera = cameras_by_id.get(area.camera_id)
            if camera is not None:
                camera['areas'].append(item)
        return cameras_by_id, areas_by_id

    @staticmethod
    def _scope_from_zone(zone: PresenceZoneModel,
                         cameras_by_id: dict[int, dict],
                         areas_by_id: dict[int, dict]) -> dict[int, set[int] | None]:
        allowed: dict[int, set[int] | None] = {}
        for binding in zone.bindings or []:
            if not binding.active:
                continue
            if binding.entity_type == 'camera':
                if binding.entity_id in cameras_by_id:
                    allowed[binding.entity_id] = None
            elif binding.entity_type == 'camera_area':
                area = areas_by_id.get(binding.entity_id)
                if area is None:
                    continue
                camera_id = area['camera_id']
                if camera_id not in cameras_by_id:
                    continue
                if camera_id in allowed and allowed[camera_id] is None:
                    continue
                allowed.setdefault(camera_id, set()).add(binding.entity_id)
        return allowed

    @staticmethod
    def _scope_from_text(text: str,
                         cameras_by_id: dict[int, dict],
                         areas_by_id: dict[int, dict]) -> dict[int, set[int] | None]:
        normalized = normalize_voice_text(text)
        matched: dict[int, set[int] | None] = {}
        for camera_id, camera in cameras_by_id.items():
            label = normalize_voice_text(camera['camera_name'])
            if label and label in normalized:
                matched[camera_id] = None
        for area_id, area in areas_by_id.items():
            label = normalize_voice_text(area['area_name'])
            if not label or label not in normalized:
                continue
            camera_id = area['camera_id']
            if camera_id not in cameras_by_id:
                continue
            if camera_id in matched and matched[camera_id] is None:
                continue
            matched.setdefault(camera_id, set()).add(area_id)
        if matched:
            return matched
        return {camera_id: None for camera_id in cameras_by_id}

    @staticmethod
    def _cameras_for_scope(scope: dict[int, set[int] | None],
                           cameras_by_id: dict[int, dict]) -> list[dict]:
        selected = []
        for camera_id, allowed_areas in scope.items():
            camera = cameras_by_id.get(camera_id)
            if camera is None:
                continue
            if allowed_areas is None:
                areas = [dict(area) for area in camera['areas']]
            else:
                areas = [
                    dict(area)
                    for area in camera['areas']
                    if area['area_id'] in allowed_areas
                ]
            selected.append({
                **camera,
                'areas': areas,
            })
        return selected

    @staticmethod
    def _scope_condition(scope: dict[int, set[int] | None]):
        conditions = []
        for camera_id, area_ids in scope.items():
            if area_ids is None:
                conditions.append(CameraEventEntity.camera_id == camera_id)
            elif area_ids:
                conditions.append(and_(
                    CameraEventEntity.camera_id == camera_id,
                    CameraEventEntity.area_id.in_(area_ids),
                ))
        if not conditions:
            return None
        return or_(*conditions)

    @staticmethod
    def _event_dict(event: CameraEventEntity,
                    cameras_by_id: dict[int, dict],
                    areas_by_id: dict[int, dict]) -> dict[str, Any]:
        camera = cameras_by_id.get(event.camera_id) or {}
        area = areas_by_id.get(event.area_id) if event.area_id else None
        return {
            'event_id': event.id,
            'camera_id': event.camera_id,
            'camera_name': camera.get('camera_name') or f'Камера #{event.camera_id}',
            'area_id': event.area_id,
            'area_name': area['area_name'] if area else None,
            'action': event.action,
            'type': event.type,
            'start': event.start.isoformat() if event.start else None,
            'end': event.end.isoformat() if event.end else None,
            'duration': event.duration,
            'has_recording': event.camera_recording_id is not None,
        }

    @classmethod
    def _query_motion(cls, scope: dict[int, set[int] | None],
                      cameras_by_id: dict[int, dict],
                      areas_by_id: dict[int, dict]) -> tuple[list[dict], dict | None]:
        condition = cls._scope_condition(scope)
        if condition is None:
            return [], None
        active_cutoff = datetime.now() - ACTIVE_MOTION_MAX_AGE
        with read_session() as session:
            active_rows = session.exec(
                select(CameraEventEntity)
                .where(
                    condition,
                    CameraEventEntity.action == MOTION_START,
                    CameraEventEntity.end.is_(None),
                    CameraEventEntity.start >= active_cutoff,
                )
                .order_by(CameraEventEntity.start.desc())
                .limit(10)
            ).all()
            active_rows = [
                row for row in active_rows
                if cameras_by_id.get(row.camera_id, {}).get('online')
            ]
            last_row = session.exec(
                select(CameraEventEntity)
                .where(
                    condition,
                    CameraEventEntity.action.in_(MOTION_ACTIONS),
                )
                .order_by(CameraEventEntity.start.desc())
                .limit(1)
            ).first()
            active = [
                cls._event_dict(row, cameras_by_id, areas_by_id)
                for row in active_rows
            ]
            last = (
                cls._event_dict(last_row, cameras_by_id, areas_by_id)
                if last_row is not None else None
            )
            return active, last

    @staticmethod
    def _parse_dt(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    @classmethod
    def _format_dt(cls, value: str | None) -> str:
        dt = cls._parse_dt(value)
        if dt is None:
            return 'время неизвестно'
        if dt.date() == datetime.now().date():
            return dt.strftime('%H:%M:%S')
        return dt.strftime('%d.%m.%Y %H:%M:%S')

    @staticmethod
    def _format_duration(seconds: float | None) -> str:
        if seconds is None:
            return 'без завершения'
        total = max(0, int(round(seconds)))
        if total < 60:
            return f'{total} сек'
        minutes, sec = divmod(total, 60)
        if minutes < 60:
            return f'{minutes} мин' + (f' {sec} сек' if sec else '')
        hours, minutes = divmod(minutes, 60)
        return f'{hours} ч' + (f' {minutes} мин' if minutes else '')

    @staticmethod
    def _camera_list(cameras_by_id: dict[int, dict],
                     scope: dict[int, set[int] | None]) -> list[dict]:
        return VoiceCameraService._cameras_for_scope(scope, cameras_by_id)

    @staticmethod
    def _camera_status_text(camera: dict) -> str:
        if not camera['active']:
            status = 'отключена'
        elif camera['online']:
            status = 'в сети'
        else:
            status = 'не в сети'
        text = f'камера «{camera["camera_name"]}» — {status}'
        if camera['areas']:
            names = ', '.join(f'«{area["area_name"]}»' for area in camera['areas'])
            word = 'зоны' if len(camera['areas']) > 1 else 'зона'
            text += f' ({word}: {names})'
        return text

    @staticmethod
    def _camera_statuses(cameras: list[dict]) -> str:
        return '; '.join(
            VoiceCameraService._camera_status_text(camera)
            for camera in cameras
        )

    @classmethod
    def _event_text(cls, event: dict) -> str:
        location = f'камера «{event["camera_name"]}»'
        if event.get('area_name'):
            location += f', зона «{event["area_name"]}»'
        details = cls._format_dt(event.get('start'))
        if event.get('duration') is not None:
            details += f', {cls._format_duration(event["duration"])}'
        if event.get('has_recording'):
            details += ', есть запись'
        return f'{location} — {details}'

    @classmethod
    def _motion_text(cls, active: list[dict], last: dict | None) -> str:
        if active:
            items = []
            for event in active[:3]:
                location = f'камера «{event["camera_name"]}»'
                if event.get('area_name'):
                    location += f', зона «{event["area_name"]}»'
                items.append(f'{location}, началось {cls._format_dt(event.get("start"))}')
            return 'сейчас движение — ' + '; '.join(items)
        if last:
            return f'последнее движение — {cls._event_text(last)}'
        return 'движений по камерам нет'

    @staticmethod
    def _capitalize(text: str) -> str:
        if not text:
            return text
        return text[0].upper() + text[1:]

    @classmethod
    def state(cls, text: str, zone: PresenceZoneModel | None,
              zones: list[PresenceZoneModel],
              zone_blocked: bool = False) -> VoiceCameraResult:
        normalized = normalize_voice_text(text)
        base_args: dict[str, Any] = {
            'zone_id': zone.id if zone is not None else None,
            'zone_name': zone.name if zone is not None else None,
            'cameras': [],
            'active_motion': False,
            'active_events': [],
            'last_motion': None,
        }
        if zone is None and zone_blocked:
            return VoiceCameraResult(
                'Не понял, какую зону показать: подходит несколько зон. '
                'Назовите зону точнее.',
                base_args,
            )

        cameras_by_id, areas_by_id = cls._load_camera_data()
        if zone is not None:
            scope = cls._scope_from_zone(zone, cameras_by_id, areas_by_id)
            if not scope:
                return VoiceCameraResult(
                    f'В зоне «{zone.name}» камеры не привязаны.',
                    base_args,
                )
        else:
            scope = cls._scope_from_text(text, cameras_by_id, areas_by_id)

        cameras = cls._camera_list(cameras_by_id, scope)
        if not cameras:
            return VoiceCameraResult(
                'Камеры не найдены.',
                base_args,
            )

        active, last = cls._query_motion(scope, cameras_by_id, areas_by_id)
        args = {
            **base_args,
            'cameras': cameras,
            'active_motion': bool(active),
            'active_events': active,
            'last_motion': last,
        }
        if len(cameras) == 1:
            args['camera_id'] = cameras[0]['camera_id']
            args['camera_name'] = cameras[0]['camera_name']

        camera_text = cls._camera_statuses(cameras)
        motion_text = cls._motion_text(active, last)
        motion_requested = any(word in normalized for word in MOTION_QUERY_WORDS)

        if zone is not None:
            clauses = (
                [motion_text, camera_text]
                if motion_requested
                else [camera_text, motion_text]
            )
            reply = f'В зоне «{zone.name}»: ' + '; '.join(clauses) + '.'
        elif motion_requested:
            reply = f'{cls._capitalize(motion_text)}; {camera_text}.'
        else:
            reply = f'Камеры: {camera_text}; {motion_text}.'
        return VoiceCameraResult(reply, args)

    @classmethod
    def zone_summary_suffix(cls, zone: PresenceZoneModel) -> str:
        """Короткая приписка о движении камер для presence.summary."""
        cameras_by_id, areas_by_id = cls._load_camera_data()
        scope = cls._scope_from_zone(zone, cameras_by_id, areas_by_id)
        if not scope:
            return ''
        active, last = cls._query_motion(scope, cameras_by_id, areas_by_id)
        if active:
            return ', движение сейчас'
        if last:
            text = f', последнее движение — {cls._format_dt(last.get("start"))}'
            if last.get('duration') is not None:
                text += f' ({cls._format_duration(last["duration"])})'
            return text
        return ', движений по камерам нет'
