# Copyright (C) 2026 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_context import RuleArtifact, public_event_url, public_media_url
from classes.storages.camera_storage import CameraStorage
from models.camera_model import CameraModelWithRelations
from repositories.camera_events_repository import CameraEventsRepository
from repositories.camera_repository import CameraRepository
from services.cameras.classes.camera_stream import CameraStream
from services.cameras.classes.stream_registry import StreamRegistry
from services.cameras.utils.cameras_helpers import resize_width


class CameraRuleActions:
    """Скриншот и видеоклип камеры по действию правила."""

    @classmethod
    def _get_stream(cls, camera_id: int) -> tuple[CameraModelWithRelations | None, CameraStream | None, str | None]:
        camera = CameraRepository.get_camera(camera_id)
        if camera is None:
            return None, None, f"Camera {camera_id} not found"
        stream = StreamRegistry.find_by_camera_id(camera_id)
        if stream is None:
            return camera, None, f"[{camera.name}] Camera stream not found"
        if not stream.opened or stream.is_stopped():
            return camera, stream, f"[{camera.name}] Camera stream is stopped"
        return camera, stream, None

    @classmethod
    def screenshot(cls, camera_id: int) -> tuple[bool, str, RuleArtifact | None]:
        camera, stream, error = cls._get_stream(camera_id)
        if error:
            return False, error, None
        if not stream.has_live_frame():
            return False, f"[{camera.name}] Camera has no live frame", None
        frame = stream.get_snapshot()
        if frame is None:
            return False, f"[{camera.name}] Camera frame is empty", None

        resized_frame = resize_width(frame, 640)
        original = CameraStorage.take_rule_screenshot(camera, frame, prefix='O')
        resized = CameraStorage.take_rule_screenshot(camera, resized_frame, prefix='R')
        event = CameraEventsRepository.add_rule_screenshot_event(
            camera_id=camera.id,
            resized_path=resized.full_path,
            original_path=original.full_path,
        )
        if event is None:
            return False, f"[{camera.name}] Failed to create screenshot event", None

        artifact = RuleArtifact(
            kind='screenshot',
            event_id=event.id,
            camera_id=camera.id,
            path=resized.full_path,
            url=public_event_url(event.id),
            media_url=public_media_url(event.id, 'screenshot'),
        )
        return True, f"[{camera.name}] Screenshot saved (event #{event.id})", artifact

    @classmethod
    def record(cls, camera_id: int, duration: int) -> tuple[bool, str, list[RuleArtifact]]:
        camera, stream, error = cls._get_stream(camera_id)
        if error:
            return False, error, []
        if not stream.has_live_frame() and not stream.write:
            return False, f"[{camera.name}] Camera has no live frame", []

        duration = max(1, int(duration))
        max_duration = camera.record_duration * 60 if camera.record_duration and camera.record_duration > 0 else None
        if max_duration:
            duration = min(duration, max_duration)

        created_event = {'event': None}
        artifacts: list[RuleArtifact] = []

        def _create_recording_event():
            frame = stream.get_snapshot()
            if frame is None:
                return None
            resized_frame = resize_width(frame, 640)
            original = CameraStorage.take_rule_screenshot(camera, frame, prefix='O')
            resized = CameraStorage.take_rule_screenshot(camera, resized_frame, prefix='R')
            event = CameraEventsRepository.start_rule_recording_event(
                camera_id=camera.id,
                resized_path=resized.full_path,
                original_path=original.full_path,
            )
            created_event['event'] = event
            return event

        reservation = stream.reserve_rule_recording(duration, _create_recording_event)
        if reservation.get('error'):
            return False, f"[{camera.name}] {reservation['error']}", []
        if reservation.get('attached'):
            active = CameraEventsRepository.get_active_event_for_camera(camera.id)
            event_id = active.id if active else None
            event_url = public_event_url(event_id)
            if active is not None and active.resized:
                artifacts.append(RuleArtifact(
                    kind='screenshot',
                    event_id=event_id,
                    camera_id=camera.id,
                    path=active.resized,
                    url=event_url,
                    media_url=public_media_url(event_id, 'screenshot') if event_id else None,
                ))
            record_path = reservation.get('output_file')
            if not record_path and active is not None and active.recording is not None:
                record_path = active.recording.path
            artifacts.append(RuleArtifact(
                kind='recording',
                event_id=event_id,
                camera_id=camera.id,
                path=record_path,
                url=event_url,
                media_url=public_media_url(event_id, 'recording') if event_id else None,
                pending=bool(event_id and not record_path),
            ))
            message = f"[{camera.name}] Attached to active recording"
            if event_id:
                message += f" (event #{event_id})"
            return True, message, artifacts

        event = created_event['event']
        event_id = event.id if event else reservation.get('event_id')
        event_url = public_event_url(event_id)
        if event is not None and event.resized:
            artifacts.append(RuleArtifact(
                kind='screenshot',
                event_id=event_id,
                camera_id=camera.id,
                path=event.resized,
                url=event_url,
                media_url=public_media_url(event_id, 'screenshot') if event_id else None,
            ))
        artifacts.append(RuleArtifact(
            kind='recording',
            event_id=event_id,
            camera_id=camera.id,
            path=None,
            url=event_url,
            media_url=public_media_url(event_id, 'recording') if event_id else None,
            pending=True,
        ))
        Logger.debug(
            f"[{camera.name}] Rule clip requested: {duration}s, event #{event_id}",
            LoggerType.CAMERAS,
        )
        return True, f"[{camera.name}] Recording started ({duration}s, event #{event_id})", artifacts
