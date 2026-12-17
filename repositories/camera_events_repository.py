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

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np
from sqlmodel import select, col
from fastapi import HTTPException

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.camera_storage import CameraStorage
from services.cameras.utils.cameras_helpers import resize_width
from database.session import write_session, read_session
from entities.camera_event import CameraEventEntity
from entities.camera_recording import CameraRecordingEntity
from entities.enums.camera_record_type_enum import CameraRecordTypeEnum
from models.camera_event_model import CameraEventModel, CameraEventBaseModel
from models.pagination_model import EventsPageParams, EventsPageType, TimelineParams
from repositories.base_repository import BaseRepository
from services.cameras.classes.roi_tracker import ROIEventType

if TYPE_CHECKING:
    from models.camera_model import CameraModelWithRelations


class CameraEventsRepository(BaseRepository):
    """
    Добавляет новое событие для камеры с режимом периодических скриншотов или периодического видео
    """

    entity_class = CameraEventEntity
    model_class = CameraEventModel

    @classmethod
    def add_permanent_event(
            cls,
            camera: "CameraModelWithRelations",
            frame: np.ndarray,
            record_path: str | None = None
    ):
        with write_session() as session:
            try:
                has_record = False
                # Если у камеры режим периодического видео,
                # то нужно еще кроме события, создавать и запись в таблице camera_recordings
                action = ROIEventType.STATIC_SCREENSHOT
                if camera.record_mode == CameraRecordTypeEnum.VIDEO:
                    has_record = True
                    action = ROIEventType.STATIC_VIDEO
                resized = resize_width(frame, 640)

                original_file = CameraStorage.take_screenshot(camera, frame).full_path
                resized_file = CameraStorage.take_screenshot(camera, resized).full_path

                event = CameraEventEntity()
                event.camera_id = camera.id
                event.area = None
                event.resized = resized_file
                event.original = original_file
                event.type = camera.record_mode.value
                event.action = action.value
                event.start = datetime.now()

                # Добавляем событие
                if has_record:
                    record = CameraRecordingEntity()
                    record.camera_id = camera.id
                    record.path = record_path
                    record.start = event.start
                    event.recording = record

                session.add(event)
                session.flush()

                return CameraEventModel.model_validate(
                    event.to_dict()
                )
            except Exception as e:
                Logger.err(f'[{camera.name}] Error adding permanent event: {e}', LoggerType.APP)

    @classmethod
    def close_permanent_event(cls, event: CameraEventModel):
        with write_session() as session:
            try:
                event = session.get(CameraEventEntity, event.id)
                event.end = datetime.now()
                event.duration = (event.end - event.start).total_seconds()

                if event.recording is not None:
                    event.recording.end = event.end
                    event.recording.duration = event.duration
                return CameraEventModel.model_validate(
                    event.to_dict()
                )
            except Exception as e:
                event_id = event.id  # Сохраняем ID до закрытия сессии
                Logger.err(f'Error update end for permanent event #ID{event_id}: {e}', LoggerType.APP)

    @classmethod
    def add_rule_screenshot_event(
            cls,
            camera_id: int,
            resized_path: str,
            original_path: str,
            start: datetime | None = None,
    ) -> CameraEventModel | None:
        with write_session() as session:
            try:
                now = start or datetime.now()
                event = CameraEventEntity(
                    camera_id=camera_id,
                    resized=resized_path,
                    original=original_path,
                    type=CameraRecordTypeEnum.DETECTION_SCREENSHOTS.value,
                    action=ROIEventType.RULE_SCREENSHOT.value,
                    start=now,
                    end=now,
                    duration=0,
                )
                session.add(event)
                session.flush()
                return CameraEventModel.model_validate(
                    event.to_dict(include_relationships=True)
                )
            except Exception as e:
                Logger.err(f"Error adding rule screenshot event: {e}", LoggerType.APP)

    @classmethod
    def start_rule_recording_event(
            cls,
            camera_id: int,
            resized_path: str,
            original_path: str,
            start: datetime | None = None,
    ) -> CameraEventModel | None:
        with write_session() as session:
            try:
                now = start or datetime.now()
                event = CameraEventEntity(
                    camera_id=camera_id,
                    resized=resized_path,
                    original=original_path,
                    type=CameraRecordTypeEnum.DETECTION_VIDEO.value,
                    action=ROIEventType.RULE_RECORD.value,
                    start=now,
                )
                record = CameraRecordingEntity(
                    camera_id=camera_id,
                    start=now,
                )
                event.recording = record
                session.add(event)
                session.flush()
                return CameraEventModel.model_validate(
                    event.to_dict(include_relationships=True)
                )
            except Exception as e:
                Logger.err(f"Error starting rule recording event: {e}", LoggerType.APP)

    @classmethod
    def update_recording_path(cls, recording_id: int, path: str | None):
        if not path:
            return
        with write_session() as session:
            try:
                record = session.get(CameraRecordingEntity, recording_id)
                if record is not None:
                    record.path = path
                    session.add(record)
            except Exception as e:
                Logger.err(f"Error updating recording path: {e}", LoggerType.APP)

    @classmethod
    def update_active_recording_path(cls, camera_id: int, path: str | None):
        """Проставляет path последней записи камеры, если он ещё не задан."""
        if not path:
            return
        with write_session() as session:
            try:
                record = session.exec(
                    select(CameraRecordingEntity)
                    .where(CameraRecordingEntity.camera_id == camera_id)
                    .order_by(col(CameraRecordingEntity.id).desc())
                ).first()
                if record is not None and not record.path:
                    record.path = path
                    session.add(record)
            except Exception as e:
                Logger.err(f"Error updating active recording path: {e}", LoggerType.APP)

    @classmethod
    def finish_rule_recording(
            cls,
            event_id: int,
            recording_id: int,
            path: str | None,
            end: datetime | None = None,
    ):
        with write_session() as session:
            try:
                now = end or datetime.now()
                event = session.get(CameraEventEntity, event_id)
                record = session.get(CameraRecordingEntity, recording_id)
                if event is not None:
                    event.end = now
                    event.duration = (now - event.start).total_seconds() if event.start else 0
                    session.add(event)
                if record is not None:
                    record.end = now
                    record.duration = (now - record.start).total_seconds() if record.start else 0
                    if path:
                        record.path = path
                    session.add(record)
            except Exception as e:
                Logger.err(f"Error finishing rule recording: {e}", LoggerType.APP)

    @classmethod
    def get_active_event_for_camera(cls, camera_id: int) -> CameraEventModel | None:
        with read_session() as session:
            try:
                event = session.exec(
                    select(CameraEventEntity)
                    .where(
                        CameraEventEntity.camera_id == camera_id,
                        CameraEventEntity.end.is_(None),
                    )
                    .order_by(CameraEventEntity.start.desc())
                ).first()
                if event is None:
                    return None
                return CameraEventModel.model_validate(
                    event.to_dict(include_relationships=True)
                )
            except Exception as e:
                Logger.err(f"Error getting active event for camera {camera_id}: {e}", LoggerType.APP)
                return None

    @classmethod
    def update_event_end(cls, event: CameraEventEntity):
        with write_session() as sess:
            try:
                event.end = datetime.now()
                sess.add(event)
                ### sess.commit()

                return event
            except Exception as e:
                Logger.err(f"update_event_end error - {e}", LoggerType.APP)

    @classmethod
    def get_event(cls, event_id: int, relations: bool = False):
        with (read_session() as sess):
            event = sess.get(CameraEventEntity, event_id)
            if not event:
                raise HTTPException(status_code=404)
            return CameraEventModel.model_validate(
                event.to_dict(
                    include_relationships=relations
                )
            )

    @classmethod
    def delete_event(cls, event_id: int):
        with write_session() as sess:
            try:
                event = sess.get(CameraEventEntity, event_id)
                recording = event.recording
                if recording is not None:
                    other_events_with_same_record = sess.exec(
                        select(CameraEventEntity).where(CameraEventEntity.camera_recording_id == recording.id)
                    ).all()
                    count = len(other_events_with_same_record)
                    # Удаляем запись только если это последнее событие, ссылающееся на неё
                    if count == 1:
                        sess.delete(recording)
                sess.delete(event)
                return True
            except Exception as e:
                raise HTTPException(
                    status_code=500,
                    detail=str(e)
                )

    @classmethod
    def get_old_events(cls, camera: "CameraModelWithRelations") -> list["CameraEventModel"]:
        with read_session() as sess:
            try:
                cutoff_time = datetime.now() - timedelta(minutes=camera.delete_after)
                res = sess.exec(
                    select(CameraEventEntity)
                    .where(
                        (CameraEventEntity.camera_id == camera.id) &
                        (CameraEventEntity.start < cutoff_time)
                    )
                ).all()
                return [
                    CameraEventModel.model_validate(
                        ev.to_dict(
                            include_relationships=True
                        )
                    ) for ev in res
                ]
            except Exception as e:
                Logger.err(f"get_old_events error - {e}", LoggerType.APP)
                return []

    @classmethod
    def get_timeline(cls, params: TimelineParams, camera: "CameraModelWithRelations"):
        with read_session() as sess:
            try:
                from sqlalchemy import and_, or_
                from sqlalchemy.orm import selectinload
                query = (
                    select(CameraEventEntity)
                    .where(CameraEventEntity.camera_id == camera.id)
                    .where(CameraEventEntity.start <= params.end)
                    .where(
                        or_(
                            CameraEventEntity.end >= params.start,
                            and_(
                                CameraEventEntity.end.is_(None),
                                CameraEventEntity.start >= params.start,
                            ),
                        )
                    )
                    .options(
                        selectinload(CameraEventEntity.area),
                        selectinload(CameraEventEntity.recording),
                        selectinload(CameraEventEntity.camera),
                    )
                    .order_by(CameraEventEntity.start.asc())
                    .limit(2000)
                )

                timeline_entries = sess.exec(query).all()
                return [
                    CameraEventBaseModel.model_validate(
                        ev.to_dict(include_relationships=True)
                    )
                    for ev in timeline_entries
                ]
            except Exception as e:
                print(e)
                raise HTTPException(
                    status_code=500,
                    detail='Error get event timeline'
                )

    @classmethod
    def get_events(cls, params: EventsPageParams, camera: "CameraModelWithRelations"):
        with read_session() as sess:
            try:
                # Подготавливаем базовый запрос
                where_conditions = [
                    CameraEventEntity.camera_id == camera.id
                ]
                if params.event_id is not None:
                    event = cls.get_event(params.event_id)
                    if event is not None:
                        if params.direction == 'start':
                            where_conditions.extend([
                                CameraEventEntity.start >= event.start,
                                CameraEventEntity.id != event.id
                            ])
                        elif params.direction == 'end':
                            where_conditions.extend([
                                CameraEventEntity.start <= event.start,
                                CameraEventEntity.id != event.id
                            ])
                        else:
                            where_conditions.append(CameraEventEntity.start <= event.start)

                if params.type == EventsPageType.STREAM:
                    where_conditions.append(
                        col(CameraEventEntity.type).in_([
                            CameraRecordTypeEnum.VIDEO.value,
                            CameraRecordTypeEnum.SCREENSHOTS.value
                        ])
                    )
                elif params.type == EventsPageType.EVENTS:
                    where_conditions.append(
                        col(CameraEventEntity.type).in_([
                            CameraRecordTypeEnum.DETECTION_VIDEO.value,
                            CameraRecordTypeEnum.DETECTION_SCREENSHOTS.value
                        ])
                    )

                    # Используем пагинацию
                return cls.paginate(
                    session=sess,
                    page_params=params,
                    where_conditions=where_conditions,
                    order_by=col(CameraEventEntity.start).desc(),
                    include_relationships=True
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
