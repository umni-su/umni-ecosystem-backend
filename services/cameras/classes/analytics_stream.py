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

import random
import threading
import time
from typing import Optional, TYPE_CHECKING

import av
import numpy as np

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from services.cameras.utils.cameras_helpers import resize_width

if TYPE_CHECKING:
    from services.cameras.webrtc.media_hub import CameraMediaHub

# Не чаще 4 раз в секунду отдаём кадр в детекцию: субпоток обычно 15-25 fps,
# а аналитике достаточно свежего кадра на момент проверки.
_MAX_FRAME_RATE = 4.0
_MAX_ANALYTICS_WIDTH = 640


class AnalyticsStream:
    """Отдельный декодер субпотока камеры (обычно stream2) для аналитики.

    Держит собственный RTSP-коннект и публикует последний уменьшенный
    BGR-кадр в thread-safe слоте. Детекция и события по-прежнему
    выполняются в потоке основной камеры (см. CameraStream._analytics_tick),
    поэтому трекер и запись остаются однопоточными.
    """

    def __init__(
            self,
            camera_name: str,
            link: str,
            hub: Optional["CameraMediaHub"] = None,
    ):
        self.camera_name = camera_name
        self.link = link
        self.hub = hub
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._frame_time: float = 0.0
        self._cooldown = 1.0
        self._thread_native_id: int | None = None

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.active:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name=f'analytics-{self.camera_name}',
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    def get_frame(self) -> Optional[np.ndarray]:
        with self._lock:
            return self._frame

    def is_fresh(self, max_age: float = 3.0) -> bool:
        with self._lock:
            return self._frame is not None and (time.time() - self._frame_time) <= max_age

    def frame_age(self) -> float | None:
        with self._lock:
            if self._frame_time <= 0:
                return None
            return time.time() - self._frame_time

    def memory_bytes(self) -> int:
        with self._lock:
            return int(self._frame.nbytes) if self._frame is not None else 0

    def _loop(self) -> None:
        self._thread_native_id = threading.get_native_id()
        options = {
            'rtsp_transport': 'tcp',
            'timeout': '5000000',
            'max_delay': '500000',
        }
        while not self._stop_event.is_set():
            container = None
            try:
                container = av.open(self.link, options=options, timeout=10)
                self._cooldown = 1.0
                last_convert = 0.0
                for packet in container.demux():
                    if self._stop_event.is_set():
                        break
                    if packet.stream is None or packet.stream.type != 'video':
                        continue
                    for frame in packet.decode():
                        if self._stop_event.is_set():
                            break
                        # Просмотр потока распознавания через WebRTC: отдаём
                        # сырые кадры субпотока в нативном fps, только если есть зрители.
                        hub = self.hub
                        if hub is not None and hub.has_video_subscribers():
                            try:
                                hub.publish_video(frame)
                            except Exception as e:
                                Logger.debug(
                                    f"[{self.camera_name}] Analytics publish failed: {e}",
                                    LoggerType.CAMERAS,
                                )
                        now = time.monotonic()
                        if now - last_convert < 1.0 / _MAX_FRAME_RATE:
                            continue
                        last_convert = now
                        image = frame.to_ndarray(format='bgr24')
                        if image.ndim == 2:
                            image = image[:, :, None]
                        image = resize_width(image, _MAX_ANALYTICS_WIDTH)
                        with self._lock:
                            self._frame = image
                            self._frame_time = time.time()
            except Exception as e:
                if not self._stop_event.is_set():
                    Logger.debug(
                        f"[{self.camera_name}] Analytics stream error: {e}. "
                        f"Retry in {self._cooldown:.1f}s",
                        LoggerType.CAMERAS,
                    )
            finally:
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass
            if self._stop_event.is_set():
                break
            jitter = random.uniform(0, self._cooldown * 0.3)
            if self._stop_event.wait(self._cooldown + jitter):
                break
            self._cooldown = min(self._cooldown * 2, 30.0)
