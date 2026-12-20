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

from collections import deque
from datetime import datetime
from fractions import Fraction
import os
import random
import re
import threading
import time
from typing import TYPE_CHECKING, Optional, Union

import av
import cv2
import numpy as np
from av import VideoFrame
from pydantic import BaseModel

from classes.logger.logger_types import LoggerType
from config.dependencies import get_ecosystem
from classes.logger.logger import Logger
from classes.storages.camera_storage import CameraStorage
from classes.storages.facade import StorageFacade
from classes.storages.filesystem import Filesystem
from classes.thread.daemon import Daemon

from entities.enums.camera_record_type_enum import CameraRecordTypeEnum
from models.camera_model import CameraModelWithRelations
from models.enums.log_code import LogCode
from models.log_model import LogEntityCode
from repositories.camera_events_repository import CameraEventsRepository
from repositories.camera_repository import CameraRepository
from services.cameras.classes.analytics_stream import AnalyticsStream
from services.cameras.classes.camera_notifier import CameraNotifier
from services.cameras.classes.stream_registry import StreamRegistry
from services.cameras.utils.cameras_helpers import get_no_signal_frame, resize_width
from services.cameras.webrtc.media_hub import CameraMediaHub, MediaHubRegistry

if TYPE_CHECKING:
    from models.camera_event_model import CameraEventModel
    from services.cameras.classes.roi_tracker import ROIRecordEvent
    from classes.ecosystem import Ecosystem

from services.cameras.classes.roi_tracker import ROIDetectionEvent
from services.cameras.classes.roi_tracker import ROITracker


class ScreenshotResultModel(BaseModel):
    success: bool = False
    directory: str
    filename: str
    ecosystem: "Ecosystem" = None


class CameraStream:
    def __init__(self, camera: CameraModelWithRelations):
        self._stop_requested = False  # Добавляем флаг остановки
        self._stop_event = threading.Event()  # Прерываемый сигнал остановки
        # Дренаж энкодеров выполняется один раз на контейнер: encode(None)
        # безвозвратно переводит кодек в draining, повторный вызов даёт AVERROR_EOF
        self._encoder_flushed: bool = False
        self.ecosystem = get_ecosystem()
        self.id: int = 0
        self.video_pts = 0
        self.audio_pts = 0
        self.tracker: Optional[ROITracker] = None
        self.opened: bool = True
        self.camera: Optional[CameraModelWithRelations] = None
        self.link: Optional[str] = None

        # Timer processing settings
        self.silence_timer: float = 0
        self.silence_pause: float = 1.0

        # Frame processing
        self.font = cv2.FONT_HERSHEY_SIMPLEX
        self.delay_counter = 0
        self.movement_persistent_counter = 0
        self.first_frame: Optional[np.ndarray] = None
        self.next_frame: Optional[np.ndarray] = None

        # Timing
        self.time_part_start: float = 0
        self.time_prev: float = 0
        self.time_elapsed: float = 0

        # Video frames
        self.original: Optional[Union[np.ndarray | cv2.Mat]] = None
        self.resized: Optional[Union[np.ndarray | cv2.Mat]] = None

        # Threading
        self.daemon: Optional[Daemon] = None

        # Motion detection flags
        self.transient_movement_flag: bool = False
        self.movement_persistent_flag: bool = False
        self.movement_detected: bool = False

        # Storage paths
        self.path: Optional[str] = None
        self.screen_interval: int = 30
        self.screen_timer: float = 0

        # PyAV containers
        self.input_container: Optional[Union[av.container.InputContainer | av.Stream]] = None
        self.output_container: Optional[av.container.OutputContainer] = None
        self.output_stream: Optional[av.Stream] = None
        self.audio_output_stream = None
        self.write: bool = False

        # Error handling
        self.capture_error: Optional[bool] = None
        self.output_file: Optional[str] = None
        self.need_skip: bool = False
        self.need_restart: bool = False

        # Heartbeat
        self.last_frame_time = 0  # Время последнего полученного кадра
        self.heartbeat_timeout = 10  # Максимальное время без кадров (сек)
        self.heartbeat_check_interval = 5  # Интервал проверки (сек)
        self.last_heartbeat_check = 0
        self.restart_delay = 3  # Задержка между попытками перезапуска (сек)
        self.last_restart_time = 0
        self.stop_join_timeout = 6  # Ожидание завершения потока камеры при остановке (сек)
        self.reconnect_initial_delay = 1.0  # Начальная задержка переподключения (сек)
        self.reconnect_max_delay = 30.0  # Максимальная задержка переподключения (сек)

        # Метрики для диагностики/UI
        self.fps: float = 0.0
        self.frames_decoded: int = 0
        self.video_width: int | None = None
        self.video_height: int | None = None
        self.video_codec: str | None = None
        self.detection_ms_last: float = 0.0
        self.detection_ms_avg: float = 0.0
        self._started_at: float = 0.0
        self._fps_window_start = time.monotonic()
        self._fps_window_frames = 0

        # Запись: видеопакеты копируются (stream copy) без перекодирования,
        # а ring-buffer даёт преролл до события (от ближайшего keyframe).
        self._packet_ring: deque = deque()
        self._packet_ring_lock = threading.Lock()
        self._packet_ring_max_packets = 4000
        self._audio_ring: deque = deque()
        self._audio_ring_lock = threading.Lock()
        self._audio_ring_max_seconds = 15.0
        self._replay_start_mono: float | None = None
        self._thread_native_id: int | None = None
        self._output_video_copy = False
        self._copy_started = False
        self._copy_ts_offset: int | None = None
        self._copy_last_dts: int | None = None
        self._copy_frame_step: int = 3600
        self._copy_ts_fixed: int = 0

        # Детекция с субпотока (camera.secondary), если он задан в БД
        self._analytics: Optional[AnalyticsStream] = None
        self._analytics_link: Optional[str] = None

        # For permanent events
        self.permanent_event: Optional["CameraEventModel"] = None

        self._container_lock = threading.RLock()
        self._frame_lock = threading.RLock()
        self._rule_record_lock = threading.RLock()
        self._rule_recording: Optional[dict] = None

        # WebRTC: раздача A/V кадров зрителям (создаётся в set_camera).
        # analytics_hub — тот же субпоток, который декодирует AnalyticsStream.
        self.media_hub: Optional[CameraMediaHub] = None
        self.analytics_hub: Optional[CameraMediaHub] = None

        self.set_camera(camera=camera)
        dmn = 'was_none'

        if isinstance(self.daemon, Daemon):
            if not self.daemon.thread.is_alive():
                self.daemon.thread = None
                self.daemon = None
                dmn = 'was_dead'

        if self.daemon is None:
            self.daemon = Daemon(self.loop_frames)
            Logger.debug(f"👻 [{self.camera.name}] Daemon was created, reason={dmn}", LoggerType.CAMERAS)

    # Event handlers (unchanged)
    def handle_motion_start(self, event: "ROIDetectionEvent"):
        CameraNotifier.handle_motion_start(event, self)

    def handle_motion_end(self, event: "ROIDetectionEvent"):
        CameraNotifier.handle_motion_end(event, self)

    def handle_recording_start(self, event: "ROIRecordEvent"):
        if self.is_rule_recording_active():
            Logger.debug(f"[{self.camera.name}] Rule recording is active, skip detection recording start",
                         LoggerType.CAMERAS)
            return
        # Контейнер записи детекции открываем прямо здесь, в потоке камеры:
        # так ring-buffer пакетов даёт преролл до события, а PyAV-контейнер
        # остаётся в одном потоке.
        if self.is_video_detection_mode() and self.output_container is None:
            if not self.create_output_container(CameraStorage.video_detections_path(self.camera)):
                Logger.err(f"[{self.camera.name}] Failed to start detection recording container",
                           LoggerType.CAMERAS)
                return
            if self.output_file:
                CameraEventsRepository.update_active_recording_path(self.camera.id, self.output_file)
        self.write = True
        CameraNotifier.handle_recording_start(event, self)

    def handle_recording_end(self, event: "ROIRecordEvent"):
        CameraNotifier.handle_recording_end(event, self)

    @staticmethod
    def redact_link(link: str) -> str:
        """Скрывает логин/пароль в RTSP-ссылке для логов."""
        return re.sub(r'://[^/@]+@', '://***:***@', link)

    def prepare_link(self, camera: CameraModelWithRelations, secondary: bool = False):
        userinfo = ''
        if camera.username is not None and camera.password is not None:
            password = self.ecosystem.crypto.decrypt(camera.password)
            userinfo = f'{camera.username}:{password}@'
        stream = camera.primary
        if secondary and camera.secondary:
            stream = camera.secondary
        # ONVIF возвращает полный RTSP URI (с портом и query-параметрами) —
        # используем его как есть, лишь добавляя креды камеры.
        if stream and '://' in stream:
            scheme, rest = stream.split('://', 1)
            if '@' in rest.split('/', 1)[0]:
                return stream
            return f'{scheme}://{userinfo}{rest}'
        port = 554
        if camera.port is not None:
            port = camera.port
        proto = ''
        if camera.protocol is not None:
            proto = camera.protocol
        return f'{proto.lower()}://{userinfo}{camera.ip}:{port}/{stream}'

    def set_camera(self, camera: CameraModelWithRelations):
        previous = self.camera
        mode_changed = previous is not None and previous.record_mode != camera.record_mode
        changed_fields: dict = {}

        self.need_skip = True
        if previous is not None and previous.model_dump() != camera.model_dump():
            changed_fields = {
                field: (getattr(previous, field), new_value)
                for field, new_value in camera.model_dump().items()
                if hasattr(previous, field)
                   and getattr(previous, field) != new_value
            }

            # Перезапускаем RTSP только при смене полей подключения/активности.
            # cover/areas/record_mode не требуют переподключения потока.
            restart_fields = {
                'active', 'protocol', 'ip', 'port', 'username', 'primary', 'secondary'
            }
            if changed_fields:
                Logger.debug(
                    f"Changes detected in {camera.name}: "
                    f"{ {k: v for k, v in changed_fields.items() if k not in ('cover', 'areas')} }",
                    LoggerType.CAMERAS
                )
                if previous.active and not camera.active:
                    self.stop()
                elif camera.active and not previous.active:
                    if not self.opened or self.is_stopped():
                        self.start()
                    else:
                        self.need_restart = True
                elif self.opened and not self._stop_requested and any(
                        field in changed_fields for field in restart_fields):
                    self.need_restart = True

        self.camera = camera
        self.id = self.camera.id
        self.link = self.prepare_link(self.camera)
        try:
            storage_root = StorageFacade.local_path(self.camera.storage)
        except Exception as e:
            Logger.err(f"[{self.camera.name}] storage is not available: {e}", LoggerType.STORAGES)
            storage_root = os.path.abspath('./storage')
        self.path = os.path.join(storage_root, str(self.camera.id))

        # WebRTC hub'ы камеры: основной поток и поток распознавания (субпоток)
        if self.media_hub is None:
            self.media_hub = CameraMediaHub(camera_id=self.id)
            MediaHubRegistry.register(self.media_hub)
        if self.analytics_hub is None:
            self.analytics_hub = CameraMediaHub(camera_id=self.id)
            MediaHubRegistry.register(self.analytics_hub, source='analytics')

        try:
            self.silence_pause = max(0.2, float(getattr(self.camera, 'detection_interval', 1.0) or 1.0))
        except Exception:
            self.silence_pause = 1.0

        if mode_changed:
            with self._container_lock:
                self._destroy_output_container_locked()
            self.time_part_start = 0
            if self.opened and not self._stop_requested:
                self._ensure_analytics()
            else:
                self._stop_analytics()

        if isinstance(self.tracker, ROITracker):
            if previous is None or 'areas' in changed_fields or not self.tracker.rois:
                self.tracker.update_all_rois(self.camera.areas or [])
            self.tracker.update_post_roll(getattr(self.camera, 'post_roll_seconds', 5))

        self.need_skip = False

    def date_filename(self):
        return datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')

    def take_screenshot(self, path: str, prefix: str | None = None, frame: np.ndarray | None = None):
        filename = '.'.join([self.date_filename(), 'jpg'])
        if prefix is not None:
            filename = '.'.join([prefix, filename])

        if not Filesystem.exists(path):
            Filesystem.mkdir(path_or_filename=path, recursive=True)

        full_filename = os.path.join(path, filename)
        _frame = self.original if frame is None else frame
        res = cv2.imwrite(filename=full_filename, img=_frame)

        return ScreenshotResultModel(
            success=res,
            directory=path,
            filename=filename,
        )

    #
    # def get_current_cover(self, w: int) -> str | None:
    #     """Безопасно возвращает текущий кадр"""
    #     return CameraStorage.get_cover(camera=self.camera, width=w)

    def _stop_analytics(self) -> None:
        analytics = self._analytics
        self._analytics = None
        self._analytics_link = None
        if analytics is not None:
            try:
                analytics.stop()
            except Exception as e:
                Logger.debug(f"[{self.camera.name}] Analytics stream stop failed: {e}", LoggerType.CAMERAS)

    def _ensure_analytics(self) -> None:
        """Запускает/останавливает декодер субпотока для аналитики."""
        if not self.is_detection_mode() or not self.camera.secondary:
            self._stop_analytics()
            return
        link = self.prepare_link(self.camera, secondary=True)
        if self._analytics is not None and self._analytics_link == link and self._analytics.active:
            return
        self._stop_analytics()
        self._analytics_link = link
        self._analytics = AnalyticsStream(
            camera_name=self.camera.name,
            link=link,
            hub=self.analytics_hub,
        )
        self._analytics.start()
        Logger.debug(
            f"[{self.camera.name}] Analytics stream started: {self.redact_link(link)}",
            LoggerType.CAMERAS,
        )

    def _process_detection_frame(self, original: np.ndarray, resized: np.ndarray) -> None:
        detect_started = time.perf_counter()
        self.tracker.detect_changes(resized, original)
        detect_ms = (time.perf_counter() - detect_started) * 1000.0
        self.detection_ms_last = detect_ms
        self.detection_ms_avg = (
            detect_ms if self.detection_ms_avg <= 0
            else self.detection_ms_avg * 0.8 + detect_ms * 0.2
        )

    def _secondary_analytics_ready(self, max_age: float = 3.0) -> bool:
        analytics = self._analytics
        return analytics is not None and analytics.is_fresh(max_age)

    def _analytics_tick(self) -> None:
        """Детекция по кадру субпотока (вызывается в потоке основной камеры)."""
        analytics = self._analytics
        if analytics is None or self.tracker is None or not self.is_detection_mode():
            return
        now = time.time()
        if now - self.silence_timer <= self.silence_pause:
            return
        if not analytics.is_fresh(3.0):
            return
        frame = analytics.get_frame()
        if frame is None:
            return
        resized = resize_width(frame, 640)
        with self._frame_lock:
            self.original = frame
            self.resized = resized
        self._process_detection_frame(frame, resized)
        self.silence_timer = now

    def get_current_frame(self) -> np.ndarray:
        """Безопасно возвращает текущий кадр"""
        with self._frame_lock:
            if self.resized is not None and self.opened:
                return self.resized.copy()
        return self.get_no_signal_frame()

    def memory_estimate_bytes(self) -> int:
        """Оценка памяти, удерживаемой камерой (без общего RSS процесса)."""
        total = 0
        try:
            with self._packet_ring_lock:
                total += sum(packet.size or 0 for _, packet in self._packet_ring)
            with self._audio_ring_lock:
                for _, frame in self._audio_ring:
                    total += int(frame.samples) * 2 * max(1, len(frame.layout.channels))
            with self._frame_lock:
                if self.original is not None:
                    total += int(self.original.nbytes)
                if self.resized is not None:
                    total += int(self.resized.nbytes)
            tracker = self.tracker
            if tracker is not None:
                for arr in (tracker._prev_gray, tracker._last_valid_gray, tracker.frame_diff):
                    if arr is not None:
                        total += int(arr.nbytes)
                total += sum(int(mask.nbytes) for mask in tracker._mask_cache.values())
            analytics = self._analytics
            if analytics is not None:
                total += analytics.memory_bytes()
            for hub in (self.media_hub, self.analytics_hub):
                if hub is not None:
                    total += hub.memory_estimate_bytes()
        except Exception:
            pass
        return total

    def get_thread_ids(self) -> set[int]:
        ids = set()
        if self._thread_native_id:
            ids.add(int(self._thread_native_id))
        analytics = self._analytics
        if analytics is not None and analytics._thread_native_id:
            ids.add(int(analytics._thread_native_id))
        return ids

    def unregister(self) -> None:
        """Снимает hub'ы камеры с глобального реестра (при удалении камеры)."""
        self._stop_analytics()
        self.media_hub = None
        self.analytics_hub = None
        MediaHubRegistry.unregister(self.id)
        MediaHubRegistry.unregister(self.id, source='analytics')

    def has_live_frame(self) -> bool:
        now = time.time()
        return (
            self.opened
            and not self._stop_requested
            and self.last_frame_time > 0
            and now - self.last_frame_time <= self.heartbeat_timeout
        )

    def get_snapshot(self) -> Optional[np.ndarray]:
        """Копия последнего оригинального кадра (или resized), None если кадра нет."""
        with self._frame_lock:
            if self.original is not None:
                return self.original.copy()
            if self.resized is not None:
                return self.resized.copy()
        return None

    def is_rule_recording_active(self) -> bool:
        with self._rule_record_lock:
            return self._rule_recording is not None

    def reserve_rule_recording(self, duration: float, create_callback):
        """Зарезервировать запись по действию правила.

        Если поток уже пишет (постоянная/детекционная запись) — возвращаем
        attached=True, запись не трогаем. Иначе создаём событие/запись через
        callback и запускаем контейнер из потока loop_frames.
        """
        with self._rule_record_lock:
            if (self.write or self.permanent_event is not None
                    or self._rule_recording is not None):
                return {
                    'attached': True,
                    'output_file': self.output_file,
                }
            event_model = create_callback()
            if event_model is None or event_model.recording is None:
                return {'attached': False, 'error': 'Failed to create recording event'}
            self._rule_recording = {
                'event_id': event_model.id,
                'recording_id': event_model.recording.id,
                'deadline': time.time() + max(1.0, float(duration)),
                'started': False,
                'path': None,
                'done': False,
            }
            return {
                'attached': False,
                'event_id': event_model.id,
                'recording_id': event_model.recording.id,
                'pending': True,
            }

    def _rule_recording_tick(self):
        with self._rule_record_lock:
            rec = self._rule_recording
        if rec is None:
            return

        if not rec['started']:
            if self.output_container is None and not self.write:
                if not self.create_output_container(CameraStorage.video_rules_path(self.camera)):
                    self._complete_rule_recording(rec, None)
                    return
                self.write = True
                with self._rule_record_lock:
                    rec['started'] = True
                    rec['path'] = self.output_file
                CameraEventsRepository.update_recording_path(rec['recording_id'], self.output_file)
                Logger.debug(f"[{self.camera.name}] Rule recording started: {self.output_file}", LoggerType.CAMERAS)
            elif self.output_container is not None:
                with self._rule_record_lock:
                    rec['started'] = True
                    rec['path'] = self.output_file
            return

        if self.output_container is None:
            self.write = False
            self._complete_rule_recording(rec, rec.get('path'))
            return

        if time.time() >= rec['deadline']:
            path = rec.get('path') or self.output_file
            self.write = False
            self.destroy_output_container()
            self._complete_rule_recording(rec, path)

    def _complete_rule_recording(self, rec: dict, path: Optional[str]):
        with self._rule_record_lock:
            if rec.get('done') or self._rule_recording is not rec:
                return
            rec['done'] = True
            self._rule_recording = None
        CameraEventsRepository.finish_rule_recording(
            event_id=rec['event_id'],
            recording_id=rec['recording_id'],
            path=path,
            end=datetime.now(),
        )
        Logger.debug(f"[{self.camera.name}] Rule recording finished: {path}", LoggerType.CAMERAS)

    def _finalize_rule_recording_on_stop(self):
        with self._rule_record_lock:
            rec = self._rule_recording
        if rec is None:
            return
        path = rec.get('path') or self.output_file
        self.write = False
        self.destroy_output_container()
        self._complete_rule_recording(rec, path)

    def _publish_video_frame(self, frame: av.VideoFrame) -> None:
        """Публикует декодированный видео-кадр WebRTC-зрителям (если они есть)."""
        hub = self.media_hub
        if hub is None or not hub.has_video_subscribers():
            return
        try:
            hub.publish_video(frame)
        except Exception as e:
            Logger.debug(f"[{self.camera.name}] publish_video failed: {e}", LoggerType.CAMERAS)

    def _publish_audio_frame(self, frame: av.AudioFrame) -> None:
        """Публикует декодированный аудио-кадр WebRTC-зрителям.

        Не проверяем заранее наличие подписчиков: publish_audio сам выставит
        флаг has_audio (нужен PeerSession для добавления аудиотрека) и выйдет,
        если слушателей ещё нет.
        """
        hub = self.media_hub
        if hub is None:
            return
        try:
            hub.publish_audio(frame)
        except Exception as e:
            Logger.debug(f"[{self.camera.name}] publish_audio failed: {e}", LoggerType.CAMERAS)

    @staticmethod
    def _clone_packet(packet: av.Packet) -> av.Packet:
        """Создаёт независимую копию пакета (для ring-buffer/записи)."""
        clone = av.Packet(bytes(packet))
        clone.pts = packet.pts
        clone.dts = packet.dts
        clone.duration = packet.duration
        clone.time_base = packet.time_base
        clone.is_keyframe = packet.is_keyframe
        # stream у нового Packet уже None; присваивать None нельзя —
        # PyAV принимает только av.stream.Stream. Задаётся перед mux.
        return clone

    @staticmethod
    def _clone_audio_frame(frame: av.AudioFrame) -> av.AudioFrame:
        clone = av.AudioFrame(
            format=frame.format.name,
            layout=frame.layout.name,
            samples=frame.samples,
        )
        clone.sample_rate = frame.sample_rate
        for index, plane in enumerate(frame.planes):
            target = clone.planes[index]
            target_size = target.buffer_size
            raw = bytes(plane)
            # У декодированных кадров бывает выравнивание сверх samples:
            # копируем ровно размер целевой плоскости.
            if len(raw) < target_size:
                raw = raw + b'\x00' * (target_size - len(raw))
            elif len(raw) > target_size:
                raw = raw[:target_size]
            target.update(raw)
        return clone

    def _get_pre_roll_seconds(self) -> float:
        try:
            return max(0.0, float(getattr(self.camera, 'pre_roll_seconds', 1) or 0))
        except Exception:
            return 1.0

    def _remember_video_packet(self, packet: av.Packet) -> None:
        """Хранит видеопакеты за pre_roll_seconds (с запасом до keyframe)."""
        try:
            clone = self._clone_packet(packet)
        except Exception:
            return
        now = time.monotonic()
        pre_roll = self._get_pre_roll_seconds()
        target = now - pre_roll
        with self._packet_ring_lock:
            self._packet_ring.append((now, clone))
            # Оставляем последний keyframe не позже целевой точки и всё после.
            keep_from = None
            for index, (timestamp, pkt) in enumerate(self._packet_ring):
                if pkt.is_keyframe and timestamp <= target:
                    keep_from = index
            if keep_from:
                for _ in range(keep_from):
                    self._packet_ring.popleft()
            if len(self._packet_ring) > self._packet_ring_max_packets:
                keyframes = [
                    index for index, (_, pkt) in enumerate(self._packet_ring)
                    if pkt.is_keyframe
                ]
                if keyframes:
                    cut = keyframes[-1]
                    for _ in range(cut):
                        self._packet_ring.popleft()
                else:
                    self._packet_ring.clear()

    def _remember_audio_frame(self, frame: av.AudioFrame) -> None:
        try:
            clone = self._clone_audio_frame(frame)
        except Exception:
            return
        now = time.monotonic()
        with self._audio_ring_lock:
            self._audio_ring.append((now, clone))
            cutoff = now - self._audio_ring_max_seconds
            while self._audio_ring and self._audio_ring[0][0] < cutoff:
                self._audio_ring.popleft()

    def _replay_audio_ring(self, start_mono: float) -> None:
        """Кодирует в новую запись буферизованное аудио с момента старта видео."""
        if self.audio_output_stream is None or self.output_container is None:
            return
        with self._audio_ring_lock:
            buffered = [
                (timestamp, frame) for timestamp, frame in self._audio_ring
                if timestamp >= start_mono - 0.1
            ]
        for _, frame in buffered:
            try:
                clone = self._clone_audio_frame(frame)
                clone.pts = self.audio_pts
                self.audio_pts += clone.samples
                for packet in self.audio_output_stream.encode(clone):
                    self.output_container.mux(packet)
            except Exception as e:
                Logger.debug(f"[{self.camera.name}] Pre-roll audio mux error: {e}", LoggerType.CAMERAS)
                break

    def _prepare_copy_packet(self, packet: av.Packet) -> av.Packet:
        """Готовит пакет к stream copy с монотонными DTS/PTS.

        Некоторые камеры (и RTSP-потоки с перепадами RTP-таймстампов)
        отдают пакеты с немонотонным DTS — ffmpeg mp4-муксер на таком
        пакете возвращает EINVAL. Подправляем таймстемпы, сохраняя
        относительный шаг кадров и порядок следования пакетов.
        """
        clone = self._clone_packet(packet)
        clone.stream = self.output_stream
        orig_dts = packet.dts if packet.dts is not None else packet.pts
        orig_pts = packet.pts if packet.pts is not None else orig_dts

        if orig_dts is not None and self._copy_ts_offset is None:
            self._copy_ts_offset = orig_dts
        offset = self._copy_ts_offset or 0

        if orig_dts is None:
            dts = (self._copy_last_dts + self._copy_frame_step
                   if self._copy_last_dts is not None else 0)
            pts = dts
            fixed = self._copy_last_dts is not None
        else:
            dts = int(orig_dts - offset)
            pts = int((orig_pts if orig_pts is not None else orig_dts) - offset)
            fixed = False
            if pts < 0:
                shift = -pts
                pts += shift
                dts += shift
                fixed = True
            if self._copy_last_dts is not None and dts <= self._copy_last_dts:
                shift = self._copy_last_dts + self._copy_frame_step - dts
                dts += shift
                pts += shift
                fixed = True

        if fixed:
            self._copy_ts_fixed += 1
            if self._copy_ts_fixed <= 3:
                Logger.debug(
                    f"[{self.camera.name}] Copy timestamp fixed: "
                    f"orig(pts={packet.pts}, dts={packet.dts}) -> (pts={pts}, dts={dts})",
                    LoggerType.CAMERAS,
                )

        self._copy_last_dts = dts
        clone.pts = pts
        clone.dts = dts
        clone.time_base = packet.time_base or (self.output_stream.time_base if self.output_stream else None)
        if clone.duration is None:
            clone.duration = self._copy_frame_step
        return clone

    def _mux_video_packet_copy(self, packet: av.Packet) -> None:
        """Mux видеопакета без перекодирования в активную запись."""
        if (not self._output_video_copy or self.output_container is None
                or not self.write or self.output_stream is None):
            return
        if not self._copy_started:
            if not packet.is_keyframe:
                return
            self._copy_started = True
        try:
            self.output_container.mux(self._prepare_copy_packet(packet))
        except Exception as e:
            Logger.err(
                f"[{self.camera.name}] Video copy mux error "
                f"(pts={packet.pts}, dts={packet.dts}, key={packet.is_keyframe}): {e}",
                LoggerType.CAMERAS,
            )
            self.destroy_output_container()

    def _replay_packet_ring_copy(self) -> float | None:
        """Досылает в новую запись преролл из ring-buffer (от keyframe)."""
        if (not self._output_video_copy or self.output_stream is None
                or self.output_container is None):
            return None
        with self._packet_ring_lock:
            buffered = list(self._packet_ring)
        if not buffered:
            return None
        now = time.monotonic()
        target = now - self._get_pre_roll_seconds()
        start = None
        for index, (timestamp, pkt) in enumerate(buffered):
            if pkt.is_keyframe and timestamp <= target:
                start = index
        if start is None:
            start = next(
                (index for index, (_, pkt) in enumerate(buffered) if pkt.is_keyframe),
                None,
            )
        if start is None:
            return None
        self._replay_start_mono = buffered[start][0]
        try:
            for _, packet in buffered[start:]:
                if not self._copy_started:
                    if not packet.is_keyframe:
                        continue
                    self._copy_started = True
                self.output_container.mux(self._prepare_copy_packet(packet))
        except Exception as e:
            Logger.err(f"[{self.camera.name}] Pre-roll mux error: {e}", LoggerType.CAMERAS)
            self._destroy_output_container_locked()
            return None
        return self._replay_start_mono

    def _wait_or_stop(self, seconds: float) -> bool:
        """Ждёт указанное время, но просыпается сразу при запросе остановки.

        Возвращает True, если камеру останавливают.
        """
        return self._stop_event.wait(timeout=max(0.0, seconds))

    def _create_input_container(self) -> bool:
        """Открывает входной контейнер с ограниченным экспоненциальным backoff.

        Вместо неограниченной рекурсии выполняет цикл повторов с джиттером,
        который прерывается при остановке камеры.
        Возвращает True при успехе, False если камеру остановили.
        """
        options = {
            'rtsp_transport': 'tcp',
            'timeout': '5000000',  # 5 seconds timeout
            'max_delay': '500000',  # Max packet delay
        }

        delay = self.reconnect_initial_delay
        while not self._stop_requested:
            try:
                self.input_container = av.open(self.link, options=options, timeout=10)
                self.capture_error = False
                self.video_width = None
                self.video_height = None
                self.video_codec = None
                if self.media_hub is not None and len(self.input_container.streams.audio) > 0:
                    self.media_hub.mark_audio_available()
                if not self.camera.online:
                    CameraRepository.set_online(camera_id=self.camera.id)
                    Logger.info(
                        f"🎉 [{self.camera.name}] Camera online!",
                        LoggerType.CAMERAS,
                        with_db=True,
                        entity_code=LogEntityCode(
                            id=self.camera.id,
                            code=LogCode.CAMERA_ONLINE
                        )
                    )
                Logger.debug(
                    f"🎉 [{self.camera.name}] Start capture on link {self.redact_link(self.link)}",
                    LoggerType.CAMERAS
                )
                return True
            except Exception as e:
                self.input_container = None
                self.capture_error = True
                if self.camera.online:
                    CameraRepository.set_online(camera_id=self.camera.id, online=False)
                    Logger.err(
                        f"⚠️ [{self.camera.name}] Camera offline: {self.redact_link(str(e))}",
                        LoggerType.CAMERAS,
                        with_db=True,
                        entity_code=LogEntityCode(
                            id=self.camera.id,
                            code=LogCode.CAMERA_OFFLINE
                        )
                    )
                Logger.err(
                    f"⚠️ [{self.camera.name}] Failed to open stream: "
                    f"{self.redact_link(str(e))}. Retry in {delay:.1f}s",
                    LoggerType.CAMERAS
                )
                # Экспоненциальный backoff с джиттером, прерываемый остановкой
                jitter = random.uniform(0, delay * 0.3)
                if self._wait_or_stop(delay + jitter):
                    break
                delay = min(delay * 2, self.reconnect_max_delay)

        Logger.debug(f"🛑 [{self.camera.name}] Input container creation stopped", LoggerType.CAMERAS)
        return False

    def create_input_container(self) -> bool:
        if self.input_container is None:
            return self._create_input_container()
        return True

    def stop_input_container(self):
        with self._container_lock:
            if self.input_container is not None:
                self.input_container.close()
                self.input_container = None
        with self._packet_ring_lock:
            self._packet_ring.clear()
        with self._audio_ring_lock:
            self._audio_ring.clear()

    def is_record_permanent(self):
        return self.is_video_mode() or self.is_screenshots_mode()

    def is_screenshots_mode(self):
        return self.camera.record_mode == CameraRecordTypeEnum.SCREENSHOTS

    def is_video_mode(self):
        return self.camera.record_mode == CameraRecordTypeEnum.VIDEO

    def is_video_detection_mode(self):
        return self.camera.record_mode == CameraRecordTypeEnum.DETECTION_VIDEO

    def is_screenshot_detection_mode(self):
        return self.camera.record_mode == CameraRecordTypeEnum.DETECTION_SCREENSHOTS

    def is_detection_mode(self):
        return self.is_screenshot_detection_mode() or self.is_video_detection_mode()

    def stop_write_video(self):
        self.write = False

    def write_frame_safe(self, frame: VideoFrame):
        if self.output_container is None or frame is None:
            return False
        # Видео в copy-режиме пишется на уровне пакетов в loop_frames.
        if self._output_video_copy:
            return True

        try:
            # Convert numpy array to PyAV frame
            av_frame = frame

            # Ensure the frame has the same format as the stream
            if self.output_stream is not None:
                av_frame = av_frame.reformat(
                    width=self.output_stream.width,
                    height=self.output_stream.height,
                    format=self.output_stream.format
                )

                # Set the PTS (Presentation Time Stamp)
                if not hasattr(self, 'video_pts'):
                    self.video_pts = 0

                # Calculate PTS increment based on time_base and frame rate
                av_frame.pts = self.video_pts
                input_video_stream = self.input_container.streams.video[0]
                fps = input_video_stream.average_rate
                pts_increment = int(self.output_stream.time_base.denominator / fps)
                self.video_pts += pts_increment

                # Encode and write the frame
                for packet in self.output_stream.encode(av_frame):
                    self.output_container.mux(packet)

            return True

        except EOFError as e:
            self.destroy_output_container()
        except Exception as e:
            Logger.err(f"[{self.camera.name}] PyAV Writer Error: {e}", LoggerType.CAMERAS)
            self.destroy_output_container()
            return False

    def is_file_valid(self, filepath: str) -> bool:
        try:
            with av.open(filepath) as container:
                if len(container.streams.video) == 0:
                    return False
                # Проверяем, что можем прочитать первый кадр
                for frame in container.decode(video=0):
                    if frame is not None:
                        return True
                    break
            return False
        except:
            return False

    def destroy_output_container(self):
        with self._container_lock:
            self._destroy_output_container_locked()

    def _destroy_output_container_locked(self):
        if self.output_container is None:
            return

        try:
            # Сначала флашим все данные
            self.flush_output_container()

            # Затем закрываем контейнер
            if self.output_container is not None:
                self.output_container.close()
                Logger.debug(f"🔳️ [{self.camera.name}] Output container stopped: {self.output_file}",
                             LoggerType.CAMERAS)

            # Обработка постоянных событий
            if self.is_record_permanent() and self.permanent_event is not None:
                try:
                    CameraEventsRepository.close_permanent_event(
                        event=self.permanent_event
                    )
                    Logger.debug(f'🎬 [{self.camera.name}] Permanent event end: #ID{self.permanent_event.id}]')
                except Exception as e:
                    Logger.debug(f"[{self.camera.name}] Error closing permanent event: {e}", LoggerType.CAMERAS)

        except Exception as e:
            Logger.debug(f"[{self.camera.name}] Error during container destruction: {e}", LoggerType.CAMERAS)
        finally:
            # Всегда сбрасываем состояние
            self.output_container = None
            self.output_stream = None
            if hasattr(self, 'audio_output_stream'):
                self.audio_output_stream = None
            self.output_file = None
            self.time_part_start = 0
            self.permanent_event = None
            self._output_video_copy = False
            self._copy_started = False
            self._copy_ts_offset = None
            self._copy_last_dts = None

    def create_output_container(self, path: str):
        with self._container_lock:
            return self._create_output_container_locked(path)

    def _create_output_container_locked(self, path: str):
        # не стартуем, если поток должен быть закрыт (exit приложения)
        if not self.opened:
            return

        self.video_pts = 0
        self.audio_pts = 0
        self._encoder_flushed = False

        if not Filesystem.exists(path):
            Filesystem.mkdir(path, recursive=True)

        filename = f"{self.date_filename()}.mp4"
        full_path = os.path.join(path, filename)

        options = {
            'movflags': 'frag_keyframe+empty_moov+default_base_moof',
        }
        input_video_stream = None
        input_audio_stream = None
        if self.input_container is not None:
            if len(self.input_container.streams.video) > 0:
                input_video_stream = self.input_container.streams.video[0]
            if len(self.input_container.streams.audio) > 0:
                input_audio_stream = self.input_container.streams.audio[0]

        self._output_video_copy = False
        self._copy_started = False
        self._copy_ts_offset = None
        self._copy_last_dts = None
        self._copy_ts_fixed = 0
        self._copy_frame_step = 3600
        if input_video_stream is not None:
            try:
                tb = input_video_stream.time_base
                fps = input_video_stream.average_rate
                if tb and fps and fps > 0:
                    self._copy_frame_step = max(
                        1,
                        int(Fraction(tb.denominator, tb.numerator) / fps)
                    )
            except Exception:
                self._copy_frame_step = 3600

        def create_encode_stream(container, video_stream):
            if video_stream is not None:
                width = video_stream.width
                height = video_stream.height
                fps = video_stream.average_rate
            else:
                width, height, fps = 640, 480, 25
            out_stream = container.add_stream('h264', rate=fps)
            out_stream.width = width
            out_stream.height = height
            out_stream.pix_fmt = 'yuv420p'
            if video_stream is not None:
                out_stream.time_base = video_stream.time_base
            return out_stream

        try:
            # Пишем видео без перекодирования (stream copy) — основной путь.
            copy_ok = False
            if input_video_stream is not None:
                codec = (input_video_stream.codec_context.name or '').lower()
                if codec in ('h264', 'hevc'):
                    try:
                        self.output_container = av.open(full_path, mode='w', options=options)
                        self.output_stream = self.output_container.add_stream_from_template(input_video_stream)
                        self.output_stream.time_base = input_video_stream.time_base
                        self._output_video_copy = True
                        copy_ok = True
                    except Exception as copy_error:
                        Logger.debug(
                            f"[{self.camera.name}] Stream copy unavailable ({copy_error}), "
                            f"fallback to re-encode",
                            LoggerType.CAMERAS
                        )
                        if self.output_container is not None:
                            try:
                                self.output_container.close()
                            except Exception:
                                pass
                        self.output_container = None
                        self.output_stream = None
                        self._output_video_copy = False

            if not copy_ok:
                self.output_container = av.open(full_path, mode='w', options=options)
                self.output_stream = create_encode_stream(self.output_container, input_video_stream)

            # Аудио пока кодируем в AAC: кодек исходника (G.711 и т.п.) в MP4
            # может быть несовместим, а декодирование звука почти бесплатно.
            if input_audio_stream is not None:
                in_audio_ctx = input_audio_stream.codec_context
                self.audio_output_stream = self.output_container.add_stream(
                    'aac',
                    rate=in_audio_ctx.sample_rate,
                    layout=in_audio_ctx.layout.name,
                )
                self.audio_output_stream.time_base = input_audio_stream.time_base

            self.output_file = full_path
            Logger.debug(
                f"[{self.camera.name}] Output container started: {full_path} "
                f"({'stream copy' if self._output_video_copy else 're-encode'})",
                LoggerType.CAMERAS
            )

            if self._output_video_copy:
                start_mono = self._replay_packet_ring_copy()
                if self.output_container is None:
                    return False
                if self.audio_output_stream is not None:
                    self._replay_audio_ring(
                        start_mono if start_mono is not None
                        else time.monotonic() - self._get_pre_roll_seconds()
                    )
            return True

        except Exception as e:
            Logger.err(f"[{self.camera.name}] Failed to initialize output container: {e}", LoggerType.CAMERAS)
            if self.output_container is not None:
                try:
                    self.output_container.close()
                except Exception:
                    pass
            self.output_container = None
            self.output_stream = None
            self.audio_output_stream = None
            self._output_video_copy = False
            return False

    def flush_output_container(self):
        """Досылает хвостовые пакеты энкодеров в muxer перед закрытием контейнера.

        ``encode(None)`` безвозвратно переводит кодек в draining-состояние:
        повторный вызов возвращает ``AVERROR_EOF``
        («End of file: 'avcodec_send_frame()'»), а дальнейшая запись кадров
        в такой контейнер невозможна. Поэтому дренаж выполняется ровно один
        раз на контейнер — непосредственно перед ``close()``.
        """
        if self.output_container is None or self._encoder_flushed:
            return

        self._encoder_flushed = True

        try:
            # Для видео в copy-режиме энкодера нет — дренировать нечего
            if self.output_stream is not None and not self._output_video_copy:
                for packet in self.output_stream.encode(None):  # Flush encoder
                    self.output_container.mux(packet)

            # Для аудио, если есть
            if hasattr(self, 'audio_output_stream') and self.audio_output_stream is not None:
                for packet in self.audio_output_stream.encode(None):
                    self.output_container.mux(packet)

        except EOFError:
            # Кодек уже дренирован или закрыт — флашить больше нечего
            pass
        except Exception as e:
            Logger.err(f"[{self.camera.name}] Error during flush: {e}", LoggerType.CAMERAS)

    def is_stream_alive(self):
        """Проверяет, активен ли поток, включая проверку на зависание"""
        if not self.is_opened():
            return False

        # Проверка на зависание (нет новых кадров)
        current_time = time.time()
        if current_time - self.last_frame_time > self.heartbeat_timeout:
            Logger.warn(f"⚠️ [{self.camera.name}] Stream frozen - no frames for {self.heartbeat_timeout} sec",
                        LoggerType.CAMERAS)
            return False

        try:
            # Быстрая проверка состояния контейнера
            if hasattr(self.input_container, 'is_alive'):
                return self.input_container.is_alive()
            return True
        except (av.error.FFmpegError, EOFError, OSError):
            return False

    def check_heartbeat(self):
        """Периодическая проверка состояния потока"""
        current_time = time.time()
        if current_time - self.last_heartbeat_check > self.heartbeat_check_interval:
            self.last_heartbeat_check = current_time
            if not self.is_stream_alive():
                Logger.warn(f"❤️🩹 [{self.camera.name}] Heartbeat check failed - restarting stream", LoggerType.CAMERAS)
                self.need_restart = True

    def is_opened(self):
        return isinstance(self.input_container, av.container.InputContainer)

    def loop_frames(self):
        first_run: bool = True
        need_create_input = False
        self._thread_native_id = threading.get_native_id()
        if not self.camera.active or self._stop_requested or not self.opened:
            self.opened = False
            return
        if not self._started_at:
            self._started_at = time.time()
        self._fps_window_start = time.monotonic()
        self._fps_window_frames = 0

        if self.input_container is None:
            need_create_input = True

        if need_create_input:
            self.create_input_container()
            Logger.debug(f'[{self.camera.name}] Create input container {self.is_opened()}', LoggerType.CAMERAS)

        if self.tracker is None:
            self.tracker = ROITracker(camera=self.camera)
            self.tracker.set_callbacks(
                motion_start=self.handle_motion_start,
                motion_end=self.handle_motion_end,
                recording_start=self.handle_recording_start,
                recording_end=self.handle_recording_end
            )

        # Initialize PTS counters
        self.video_pts = 0
        self.audio_pts = 0
        self._ensure_analytics()

        while self.camera.active and self.opened and not self._stop_requested:
            try:
                # Проверка heartbeat
                self.check_heartbeat()
                self._ensure_analytics()
                self._analytics_tick()

                if self._stop_requested:  # Проверка флага остановки
                    break

                if self.need_skip:
                    continue

                # Проверяем, нужно ли перезапустить контейнер
                current_time = time.time()

                if self.need_restart:
                    if (current_time - self.last_restart_time) > self.restart_delay:
                        self._perform_restart()
                    else:
                        # Не крутимся в busy-loop до истечения restart_delay
                        self._wait_or_stop(self.restart_delay)
                    continue

                if self.input_container is None:
                    self.create_input_container()
                    continue

                # Читаем пакеты вместо фреймов для лучшей синхронизации
                for packet in self.input_container.demux():
                    self.check_heartbeat()  # Проверка между пакетами

                    # Быстрый выход по запросу остановки или закрытию потока
                    if self._stop_requested or not self.opened:
                        break

                    if self.need_skip or self.need_restart:
                        break

                    # В ONVIF-профилях камера может отдавать служебный DataStream
                    # (метаданные) — у него нет decode(), такие пакеты пропускаем.
                    stream = packet.stream
                    if stream is None or stream.type not in ('video', 'audio') or not hasattr(stream, 'decode'):
                        continue

                    # Пакетный путь записи: ring-buffer для преролла и
                    # stream copy в активный контейнер (до декодирования,
                    # чтобы не зависеть от него и не перекодировать).
                    if stream.type == 'video':
                        self._remember_video_packet(packet)
                        with self._container_lock:
                            self._mux_video_packet_copy(packet)
                        self._analytics_tick()

                    # Демультиплексируем пакеты в фреймы
                    for frame in packet.decode():
                        if self._stop_requested or not self.opened:
                            break
                        self.last_frame_time = time.time()  # Обновляем время последнего кадра
                        if isinstance(frame, av.AudioFrame):
                            # Буферизуем аудио для преролла и раздаём зрителям
                            self._remember_audio_frame(frame)
                            self._publish_audio_frame(frame)

                            # Обработка аудиофреймов для записи
                            if (hasattr(self, 'audio_output_stream')
                                    and self.audio_output_stream is not None):
                                with self._container_lock:
                                    if self.output_container is not None and self.write:
                                        # Устанавливаем PTS для аудио
                                        if not hasattr(self, 'audio_pts'):
                                            self.audio_pts = 0
                                        frame.pts = self.audio_pts
                                        self.audio_pts += frame.samples

                                        # Кодируем и записываем аудиофрейм
                                        for packet in self.audio_output_stream.encode(frame):
                                            if self.audio_output_stream is not None:
                                                self.output_container.mux(packet)
                                            else:
                                                break
                                    else:
                                        self.destroy_output_container()
                            continue

                        if isinstance(frame, av.VideoFrame):
                            # Метрики декодирования
                            self.frames_decoded += 1
                            if self.video_width is None:
                                self.video_width = frame.width
                                self.video_height = frame.height
                                try:
                                    self.video_codec = self.input_container.streams.video[0].codec_context.name
                                except Exception:
                                    self.video_codec = None
                            self._fps_window_frames += 1
                            mono_now = time.monotonic()
                            fps_elapsed = mono_now - self._fps_window_start
                            if fps_elapsed >= 1.0:
                                self.fps = self._fps_window_frames / fps_elapsed
                                self._fps_window_frames = 0
                                self._fps_window_start = mono_now

                            # WebRTC: публикуем кадр зрителям до аналитики,
                            # чтобы детекция/запись не «морозили» картинку
                            self._publish_video_frame(frame)

                            now = time.time()
                            pause = now - self.silence_timer
                            elapsed = now - self.screen_timer

                            record_start = self.is_record_permanent() and self.time_part_start == 0
                            cover_due = elapsed > self.screen_interval
                            detection_due = (
                                self.is_detection_mode()
                                and not self._secondary_analytics_ready()
                                and (pause > self.silence_pause or first_run is True)
                            )

                            # Полный BGR-кадр и 640-ресайз нужны только реальным
                            # потребителям (детекция/обложка/скриншот/событие), а не
                            # каждому кадру при live-просмотре: детекция и так
                            # вызывается не чаще раза в self.silence_pause.
                            if record_start or cover_due or detection_due:
                                original = frame.to_ndarray(format='bgr24')
                                resized = resize_width(original, 640)
                                with self._frame_lock:
                                    self.original = original
                                    self.resized = resized

                            # Start permanent record or permanent screenshots
                            if record_start:
                                self.time_part_start = now

                                if self.is_screenshots_mode():
                                    res = CameraStorage.take_screenshot(self.camera, self.original)
                                    Logger.debug(
                                        f"[Camera {self.camera.name}] Take screenshot: success={res.success}, fn={res.filename}, dir={res.directory}]",
                                        LoggerType.CAMERAS)
                                elif self.is_video_mode() and (self.output_container is None):
                                    self.create_output_container(CameraStorage.video_path(self.camera))
                                    self.write = True
                                    # Create event
                                    self.permanent_event = CameraEventsRepository.add_permanent_event(
                                        camera=self.camera,
                                        frame=self.original,
                                        record_path=self.output_file
                                    )
                                    Logger.debug(
                                        f'🎬 [{self.camera.name}] Permanent event start: #ID{self.permanent_event.id}]',
                                        LoggerType.CAMERAS)

                                Logger.debug(
                                    f'📽 [{self.camera.name}] with permanent record mode: {self.camera.record_mode}',
                                    LoggerType.CAMERAS)

                            # Take cover
                            if cover_due:
                                CameraStorage.upload_cover(self.camera, self.original)
                                self.screen_timer = now

                            # Rule action recording (clip)
                            try:
                                self._rule_recording_tick()
                            except Exception as e:
                                Logger.err(f"[{self.camera.name}] Rule recording tick failed: {e}", LoggerType.CAMERAS)

                            # Write frames to output container if needed
                            with self._container_lock:
                                if self.output_container is not None and self.write:
                                    self.write_frame_safe(frame)
                                else:
                                    self.destroy_output_container()

                            if detection_due:
                                self._process_detection_frame(self.original, self.resized)
                                self.silence_timer = now

                            elif self.is_record_permanent():
                                record_part_diff = time.time() - self.time_part_start
                                if record_part_diff > self.camera.record_duration * 60:
                                    self.destroy_output_container()
                                    Logger.debug(f'Camera {self.camera.name} end record video part',
                                                 LoggerType.CAMERAS)

                            first_run = False


            except EOFError as e:
                if not self._stop_requested:  # Проверяем флаг перед обработкой ошибок
                    Logger.warn(f"⚠️ [{self.camera.name}] EOF reached, stream may be disconnected: {e}",
                                LoggerType.CAMERAS)
                    self.need_restart = True
                    self._wait_or_stop(1)
                pass

            except av.error.FFmpegError as e:
                if not self._stop_requested:  # Проверяем флаг перед обработкой ошибок
                    Logger.err(f"⚠️ [{self.camera.name}] FFmpegError: {e}", LoggerType.CAMERAS)
                    self.need_restart = True
                    self.capture_error = True
                    self._wait_or_stop(3)
            except Exception as e:
                if not self._stop_requested:  # Проверяем флаг перед обработкой ошибок
                    Logger.err(f"⚠️ [{self.camera.name}] Unexpected error: {e}", LoggerType.CAMERAS)
                    self.need_restart = True
                    self.capture_error = True
                    self._wait_or_stop(5)
        self._stop_analytics()
        try:
            self._finalize_rule_recording_on_stop()
        except Exception as e:
            Logger.debug(f"[{self.camera.name}] Error finalizing rule recording: {e}", LoggerType.CAMERAS)
        self.destroy_output_container()
        self.stop_input_container()
        self.output_container = None
        self.input_container = None
        self.opened = False

        if not self._stop_requested:
            Logger.warn(f'⛔️ [{self.camera.name}] stop stream', LoggerType.CAMERAS)

    def _perform_restart(self):
        """Выполняет полный перезапуск потока"""
        Logger.debug(f"🔄 [{self.camera.name}] Performing full restart...", LoggerType.CAMERAS)
        try:
            self.destroy_output_container()
            self.stop_input_container()
            if self.tracker is not None:
                self.tracker.reset_frame_state()
            self._ensure_analytics()
            self.create_input_container()
            self.last_frame_time = time.time()  # Сбрасываем таймер кадров
        except Exception as e:
            Logger.err(f"⚠️ [{self.camera.name}] Restart failed: {e}", LoggerType.CAMERAS)
        finally:
            self.need_restart = False
            self.last_restart_time = time.time()

    def get_no_signal_frame(self):
        return get_no_signal_frame(width=640)

    def is_stopped(self):
        return self._stop_requested

    def start(self):
        """Запуск потоков камеры"""
        if self.opened and not self._stop_requested:
            Logger.debug(f"▶️ [{self.camera.name}] Camera stream already running", LoggerType.CAMERAS)
            return

        Logger.debug(f"▶️ [{self.camera.name}] Starting camera stream...", LoggerType.CAMERAS)

        # Сбрасываем флаги
        # _stop_event сбрасываем обязательно: request_stop() ставит его и нигде
        # больше не снимает, а _wait_or_stop() прерывает им backoff в
        # _create_input_container(). Без clear() после stop() любой один
        # неудачный av.open() мгновенно рвёт ретраи и поток зависает навсегда.
        self._stop_event.clear()
        self._stop_requested = False
        self.opened = True
        self._started_at = time.time()
        self.fps = 0.0
        self._fps_window_start = time.monotonic()
        self._fps_window_frames = 0

        # Запускаем демон если он не запущен
        if self.daemon is None or not self.daemon.thread.is_alive():
            self.daemon = Daemon(self.loop_frames)
            Logger.debug(f"👻 [{self.camera.name}] Daemon started", LoggerType.CAMERAS)

        Logger.debug(f"✅ [{self.camera.name}] Camera stream started", LoggerType.CAMERAS)

    def request_stop(self):
        """Быстро выставляет флаги остановки, не дожидаясь завершения потоков.

        Позволяет сначала сигнализировать всем камерам, а затем дождаться их
        завершения параллельно (см. graceful shutdown).
        """
        # Взводим событие до проверки флага: оно прерывает ожидания/backoff
        self._stop_event.set()

        if self._stop_requested:
            return

        Logger.debug(f"🛑 [{self.camera.name}] Stopping camera stream...", LoggerType.CAMERAS)

        self._stop_requested = True
        self.opened = False

    def join_thread(self, timeout: float | None = None) -> bool:
        """Дожидается завершения потока-демона.

        Возвращает True, если поток уже завершился (или его не было).
        """
        daemon_thread = self.daemon.thread if isinstance(self.daemon, Daemon) else None
        if daemon_thread is not None and daemon_thread.is_alive():
            daemon_thread.join(timeout=timeout)
        return not (daemon_thread is not None and daemon_thread.is_alive())

    def finalize_stop(self, daemon_alive: bool):
        """Останавливает трекер и закрывает контейнеры, если поток уже завершился.

        Если поток-демон ещё жив, teardown выполнит сам loop_frames в своём
        finally — закрывать контейнеры извне нельзя (нативный крэш FFmpeg).
        """
        self._stop_analytics()
        if self.tracker is not None:
            try:
                self.tracker = None
            except Exception as e:
                Logger.debug(f"[{self.camera.name}] Error stopping tracker: {e}", LoggerType.CAMERAS)

        if not daemon_alive:
            self.destroy_output_container()
            self.stop_input_container()

        self.daemon = None

    def stop(self):
        """Корректная остановка всех потоков камеры"""
        if self._stop_requested:
            return

        self.request_stop()

        # Дожидаемся завершения потока-демона, чтобы не закрывать контейнеры,
        # пока он читает/пишет в них (иначе нативный крэш FFmpeg).
        daemon_alive = not self.join_thread(timeout=self.stop_join_timeout)
        if daemon_alive:
            Logger.warn(
                f"⚠️ [{self.camera.name}] Daemon did not stop within {self.stop_join_timeout}s, "
                f"containers will be closed by the stream thread",
                LoggerType.CAMERAS
            )

        self.finalize_stop(daemon_alive)

        Logger.debug(f"✅ [{self.camera.name}] Camera stream stopped completely", LoggerType.CAMERAS)
