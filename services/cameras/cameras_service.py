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

import threading
import time
from typing import TYPE_CHECKING

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.thread.daemon import Daemon
from services.cameras.classes.stream_registry import StreamRegistry

from repositories.camera_repository import CameraRepository
from services.base_service import BaseService
from services.cameras.classes.camera_stream import CameraStream
from services.cameras.webrtc.media_hub import MediaHubRegistry

if TYPE_CHECKING:
    from models.camera_model import CameraModelWithRelations


class CamerasService(BaseService):
    name = "cameras"
    title = 'Cameras service'
    description = 'Polls cameras and keeps camera streams in sync'
    cameras: list["CameraModelWithRelations"]
    streams: list[CameraStream] = []
    checking_thread: Daemon | None = None
    daemon: Daemon | None = None

    poll_interval = 5
    max_error_backoff = 60

    # Сигнал остановки опроса камер (используется при graceful shutdown)
    _stop_event = threading.Event()

    @classmethod
    def stop_polling(cls):
        cls._stop_event.set()

    @classmethod
    def start_polling(cls):
        cls._stop_event.clear()

    @classmethod
    def is_polling(cls) -> bool:
        return not cls._stop_event.is_set()

    def sync_camera(self, cam: "CameraModelWithRelations"):
        """Регистрирует новую камеру или обновляет существующий поток.

        Изолирован в try/except у вызывающего, чтобы одна проблемная камера
        не останавливала обработку остальных.
        """
        current_stream = StreamRegistry.find_by_camera(cam)  # Используем StreamRegistry
        if current_stream:
            current_stream.set_camera(cam)
            Logger.debug(f'[{cam.name}] Update camera in camera registry', LoggerType.CAMERAS)
        else:
            new_stream = CameraStream(camera=cam)
            StreamRegistry.add_stream(new_stream)  # Добавляем поток в реестр
            Logger.debug(f'[{cam.name}] New stream added', LoggerType.CAMERAS)

    def cameras_list_task(self):
        error_backoff = self.poll_interval
        while not self._stop_event.is_set():
            try:
                # TODO не запрашивать из БД, а удалять камеру и добавлять из REST
                cameras = CameraRepository.get_cameras() or []
                for cam in cameras:
                    if self._stop_event.is_set():
                        break
                    try:
                        self.sync_camera(cam)
                    except Exception as e:
                        cam_name = getattr(cam, 'name', cam)
                        Logger.err(
                            f'[{cam_name}] Failed to sync camera stream: {e}',
                            LoggerType.CAMERAS
                        )
                if not self._stop_event.is_set():
                    self._drop_missing_streams({cam.id for cam in cameras})
                error_backoff = self.poll_interval
            except Exception as e:
                # Любая ошибка БД/цикла не должна убивать поток управления камерами
                Logger.err(
                    f'Camera list task failed: {e}. Retry in {error_backoff}s',
                    LoggerType.CAMERAS
                )
                self._stop_event.wait(error_backoff)
                error_backoff = min(error_backoff * 2, self.max_error_backoff)
                continue
            self._stop_event.wait(self.poll_interval)

        Logger.debug('Camera list task stopped', LoggerType.CAMERAS)

    def _drop_missing_streams(self, known_ids: set[int]) -> None:
        """Останавливает и убирает из реестра потоки удалённых из БД камер."""
        for stream in StreamRegistry.get_all_streams():
            if stream.id in known_ids:
                continue
            try:
                Logger.debug(
                    f'[{stream.camera.name}] Camera removed from database, stopping stream',
                    LoggerType.CAMERAS
                )
                stream.stop()
            except Exception as e:
                Logger.err(f'[{stream.id}] Failed to stop removed camera stream: {e}', LoggerType.CAMERAS)
            finally:
                StreamRegistry.remove_stream(stream)
                stream.unregister()

    def health(self) -> tuple[bool, str | None]:
        if not self.running:
            return False, 'Service is stopped'
        if not self.is_polling():
            return False, 'Camera polling is stopped'
        if self.thread is not None and not self.thread.is_alive():
            return False, 'Service thread is not running'
        return True, None

    def metrics(self) -> dict:
        from services.cameras.metrics_service import CameraMetricsService
        from services.cameras.webrtc.manager import WebRTCManager

        streams = StreamRegistry.get_all_streams()
        running = 0
        stopped = 0
        errors = 0
        viewers = 0
        cpu = 0.0
        memory = 0.0

        for stream in streams:
            if stream.opened and not stream.is_stopped():
                running += 1
            else:
                stopped += 1
            if getattr(stream, 'capture_error', None) or getattr(stream, 'need_restart', False):
                errors += 1
            point = CameraMetricsService.latest(stream.id) or {}
            viewers += int(point.get('viewers') or 0)
            cpu += float(point.get('cpu') or 0)
            memory += float(point.get('memory') or 0)

        return {
            'polling': self.is_polling(),
            'stream_registry_state': StreamRegistry.get_state().value,
            'streams_total': len(streams),
            'streams_running': running,
            'streams_stopped': stopped,
            'streams_with_errors': errors,
            'webrtc_sessions': len(WebRTCManager.sessions_snapshot()),
            'viewers': viewers,
            'streams_cpu_percent': round(cpu, 2),
            'streams_memory_mb': round(memory, 2),
        }

    def run(self):
        Logger.debug('Starting camera streams...', LoggerType.CAMERAS)
        # Выполняется в потоке BaseService.run_while; отдельный Daemon не нужен
        self.cameras_list_task()
