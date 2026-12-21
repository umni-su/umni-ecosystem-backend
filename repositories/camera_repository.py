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
from classes.events.event_bus import event_bus
from classes.events.event_types import EventType
from classes.logger.logger_types import LoggerType
from config.dependencies import get_ecosystem
from classes.logger.logger import Logger
from database.session import write_session, read_session
from entities.camera import CameraEntity
from entities.camera_area import CameraAreaEntity
from entities.camera_event import CameraEventEntity
from entities.camera_recording import CameraRecordingEntity
from entities.enums.camera_protocol_enum import CameraProtocolEnum
from models.camera_model import CameraBaseModel, CameraModelWithRelations
from repositories.base_repository import BaseRepository
from sqlmodel import select, col, delete


class CameraRepository(BaseRepository):
    entity_class = CameraEntity
    model_class = CameraModelWithRelations

    @classmethod
    def get_cameras(cls):
        with read_session() as sess:
            try:
                cameras = sess.exec(
                    select(CameraEntity).order_by(col(CameraEntity.name).asc())
                ).all()

                return [
                    CameraModelWithRelations.model_validate(
                        camera.to_dict(
                            include_relationships=True
                        )
                    )
                    for camera in cameras
                ]
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return []

    @classmethod
    def get_camera(cls, camera_id: int) -> CameraModelWithRelations | None:
        with read_session() as sess:
            try:
                camera = sess.exec(
                    select(CameraEntity).where(CameraEntity.id == camera_id)
                ).first()

                return CameraModelWithRelations.model_validate(
                    camera.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(str(e))
                return None

    @classmethod
    def add_camera(cls, model: CameraBaseModel):
        with write_session() as sess:
            try:
                camera = cls.prepare_camera(model, CameraEntity())
                sess.add(camera)
                sess.flush()
                return CameraModelWithRelations.model_validate(
                    camera.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(f"add_camera error - {e}", LoggerType.CAMERAS)
                return None

    @classmethod
    def update_camera(cls, model: CameraBaseModel):
        with write_session() as sess:
            try:
                camera_orm = sess.get(CameraEntity, model.id)
                if camera_orm is None:
                    return None
                camera = cls.prepare_camera(model, camera_orm)
                sess.add(camera)
                sess.flush()
                return CameraModelWithRelations.model_validate(
                    camera.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(f"update_camera error - {e}", LoggerType.CAMERAS)
                return None

    @classmethod
    def delete_camera(cls, camera_id: int) -> list[str] | None:
        """Удаляет камеру и связанные записи, возвращает пути файлов для чистки диска.

        None — камера не найдена или ошибка БД. Пустой список — успех без файлов.
        """
        with write_session() as sess:
            try:
                camera = sess.get(CameraEntity, camera_id)
                if camera is None:
                    return None

                files: list[str] = []
                events = sess.exec(
                    select(CameraEventEntity).where(CameraEventEntity.camera_id == camera_id)
                ).all()
                for event in events:
                    for path in (event.original, event.resized):
                        if path:
                            files.append(path)
                recordings = sess.exec(
                    select(CameraRecordingEntity).where(CameraRecordingEntity.camera_id == camera_id)
                ).all()
                for recording in recordings:
                    if recording.path:
                        files.append(recording.path)

                # Явный порядок: события ссылаются на записи и зоны (FK NO ACTION)
                sess.exec(delete(CameraEventEntity).where(CameraEventEntity.camera_id == camera_id))
                sess.exec(delete(CameraRecordingEntity).where(CameraRecordingEntity.camera_id == camera_id))
                sess.exec(delete(CameraAreaEntity).where(CameraAreaEntity.camera_id == camera_id))
                # presence_bindings удалятся каскадом (camera_id/area_id ON DELETE CASCADE)
                sess.exec(delete(CameraEntity).where(CameraEntity.id == camera_id))
                sess.flush()
                return files
            except Exception as e:
                Logger.err(f"delete_camera error - {e}", LoggerType.CAMERAS)
                return None

    @classmethod
    def set_online(cls, camera_id: int, online: bool = True):
        result = None
        changed = False
        with write_session() as sess:
            try:
                cam = sess.get(CameraEntity, camera_id)
                if cam is None:
                    return None
                changed = cam.online != online
                cam.online = online
                sess.add(cam)
                sess.flush()
                result = CameraModelWithRelations.model_validate(
                    cam.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(str(e))
                return None
        if changed and result is not None:
            event_bus.publish(
                EventType.CAMERA_ONLINE if online else EventType.CAMERA_OFFLINE,
                camera=result,
            )
        return result

    @classmethod
    def prepare_camera(cls, model: CameraBaseModel, target: CameraEntity):
        camera = target
        try:
            camera.storage_id = model.storage_id
            camera.name = model.name
            camera.active = model.active
            camera.alerts = model.alerts
            camera.record = model.record
            camera.record_mode = (
                int(model.record_mode.value) if model.record_mode is not None else None
            )
            camera.record_duration = model.record_duration
            camera.pre_roll_seconds = model.pre_roll_seconds
            camera.post_roll_seconds = model.post_roll_seconds
            camera.detection_interval = model.detection_interval
            camera.delete_after = model.delete_after
            camera.location_id = model.location_id
            if model.protocol is not CameraProtocolEnum.USB:
                camera.ip = model.ip
                camera.port = model.port
            camera.protocol = model.protocol
            if model.change_credentials:
                camera.username = model.username
                if model.password is not None:
                    ecosystem = get_ecosystem()
                    camera.password = ecosystem.crypto.encrypt(model.password)
                else:
                    model.password = None
            camera.primary = model.primary
            camera.secondary = model.secondary
            camera.onvif = model.onvif
            camera.onvif_port = model.onvif_port
            return camera

        except Exception as e:
            Logger.err(f"[{camera.name}] prepare_camera error - {e}", LoggerType.APP)
            raise
