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

import asyncio
import threading
import time
from fractions import Fraction
from typing import Optional

import av

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType

# RTP-часы видео (90 кГц, как и в aiortc VIDEO_CLOCK_RATE)
VIDEO_CLOCK_RATE = 90000
VIDEO_TIME_BASE = Fraction(1, VIDEO_CLOCK_RATE)

# Аудио для Opus-энкодера aiortc: только 48 кГц s16 stereo/mono
AUDIO_SAMPLE_RATE = 48000
AUDIO_TIME_BASE = Fraction(1, AUDIO_SAMPLE_RATE)


class CameraMediaHub:
    """Раздаёт декодированные кадры одной камеры всем WebRTC-зрителям.

    Кадры приходят из уже существующего потока декодирования CameraStream
    (единственный RTSP-коннект на камеру). Публикация вызывается из потока
    декодирования, а подписчики (треки) ждут кадры в event loop, поэтому
    доставка идёт через ``loop.call_soon_threadsafe``.
    """

    def __init__(
            self,
            camera_id: int,
            max_video_queue: int = 4,
            max_audio_queue: int = 32,
    ):
        self.camera_id = camera_id

        self._lock = threading.Lock()
        self._video_subs: set[asyncio.Queue] = set()
        self._audio_subs: set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        self._max_video_queue = max(1, max_video_queue)
        self._max_audio_queue = max(2, max_audio_queue)

        self._clock_start = time.monotonic()
        self._audio_pts = 0
        self._resampler: Optional[av.AudioResampler] = None

        # Последний видео-кадр (уже отвязанный от буфера декодера).
        # Подписчики получают только номер кадра, а масштабирование под
        # конкретную ширину делают сами — так нет копии полного кадра на
        # каждого зрителя в потоке декодирования.
        self._latest_video: Optional[av.VideoFrame] = None
        self._video_seq = 0
        self._audio_seen = False
        self._video_dropped = 0
        self._audio_dropped = 0

    # --- Подписки ----------------------------------------------------------

    def has_video_subscribers(self) -> bool:
        with self._lock:
            return bool(self._video_subs)

    def has_audio_subscribers(self) -> bool:
        with self._lock:
            return bool(self._audio_subs)

    @property
    def has_subscribers(self) -> bool:
        return self.has_video_subscribers() or self.has_audio_subscribers()

    @property
    def has_audio(self) -> bool:
        with self._lock:
            return self._audio_seen

    def mark_audio_available(self) -> None:
        """Камера отдаёт аудиопоток (флаг нужен до создания WebRTC-сессии)."""
        with self._lock:
            self._audio_seen = True

    def video_subscriber_count(self) -> int:
        with self._lock:
            return len(self._video_subs)

    def audio_subscriber_count(self) -> int:
        with self._lock:
            return len(self._audio_subs)

    def stats(self) -> dict:
        with self._lock:
            return {
                'video_subscribers': len(self._video_subs),
                'audio_subscribers': len(self._audio_subs),
                'video_dropped': self._video_dropped,
                'audio_dropped': self._audio_dropped,
                'video_seq': self._video_seq,
            }

    def memory_estimate_bytes(self) -> int:
        total = 0
        with self._lock:
            frame = self._latest_video
            audio_subs = list(self._audio_subs)
            video_subs = list(self._video_subs)
        try:
            if frame is not None:
                total += int(frame.width) * int(frame.height) * 3 // 2
            # Очереди видео хранят только номера кадров, аудио — AudioFrame.
            for queue in audio_subs:
                for item in list(queue._queue):
                    total += int(getattr(item, 'samples', 0)) * 4
            total += len(video_subs) * 64
        except Exception:
            pass
        return total

    def subscribe_video(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_video_queue)
        with self._lock:
            self._remember_loop_locked()
            self._video_subs.add(queue)
        return queue

    def unsubscribe_video(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._video_subs.discard(queue)

    def subscribe_audio(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_audio_queue)
        with self._lock:
            self._remember_loop_locked()
            self._audio_subs.add(queue)
        return queue

    def unsubscribe_audio(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._audio_subs.discard(queue)

    def _remember_loop_locked(self) -> None:
        if self._loop is None or self._loop.is_closed():
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None

    # --- Публикация --------------------------------------------------------

    def publish_video(self, frame: av.VideoFrame) -> None:
        """Публикует видео-кадр подписчикам (вызывается из потока декодирования)."""
        with self._lock:
            subs = list(self._video_subs)
            loop = self._loop
        if not subs or loop is None or loop.is_closed():
            return

        try:
            pts = int((time.monotonic() - self._clock_start) * VIDEO_CLOCK_RATE)

            # Один раз отвязываемся от буфера декодера. Зрители получают
            # только номер кадра, а копию/масштаб делают в recv под свою
            # ширину — лишних копий полного кадра на каждого зрителя нет.
            source = frame.reformat(format='yuv420p')
            source.pts = pts
            source.time_base = VIDEO_TIME_BASE
            with self._lock:
                self._latest_video = source
                self._video_seq += 1
                seq = self._video_seq
            for queue in subs:
                self._schedule_put(loop, queue, seq, audio=False)
        except Exception as e:
            Logger.debug(f"[webrtc][camera {self.camera_id}] publish_video failed: {e}", LoggerType.CAMERAS)

    def get_video_frame(self, max_width: int = 0) -> Optional[av.VideoFrame]:
        """Возвращает свежую копию последнего кадра в нужном размере.

        Вызывается из event loop в ``HubVideoTrack.recv``. Каждый вызов
        создаёт новый объект кадра: aiortc-энкодер мутирует метаданные кадра.
        """
        with self._lock:
            source = self._latest_video
        if source is None:
            return None

        width = max(0, int(max_width or 0))
        target_width = source.width
        if width and source.width > width:
            target_width = width
        height = round(target_width * source.height / source.width) if source.width else 0
        if height < 2:
            height = 2
        height -= height % 2

        pts = source.pts
        time_base = source.time_base
        if target_width != source.width or height != source.height:
            frame = source.reformat(width=target_width, height=height, format='yuv420p')
        else:
            frame = source.reformat(format='yuv420p')
        frame.pts = pts
        frame.time_base = time_base
        return frame

    def publish_audio(self, frame: av.AudioFrame) -> None:
        """Публикует аудио-кадр подписчикам (вызывается из потока декодирования)."""
        with self._lock:
            self._audio_seen = True
            subs = list(self._audio_subs)
            loop = self._loop
        if not subs or loop is None or loop.is_closed():
            return

        try:
            if self._resampler is None:
                self._resampler = av.AudioResampler(
                    format='s16',
                    layout='stereo',
                    rate=AUDIO_SAMPLE_RATE,
                )
            for out in self._resampler.resample(frame):
                out.pts = self._audio_pts
                out.time_base = AUDIO_TIME_BASE
                self._audio_pts += out.samples
                for queue in subs:
                    self._schedule_put(loop, queue, out, audio=True)
        except Exception as e:
            Logger.debug(f"[webrtc][camera {self.camera_id}] publish_audio failed: {e}", LoggerType.CAMERAS)

    # --- Внутреннее --------------------------------------------------------

    def _schedule_put(
            self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue, item, audio: bool
    ) -> None:
        try:
            loop.call_soon_threadsafe(self._put_drop_oldest, queue, item, audio)
        except RuntimeError:
            pass

    def _put_drop_oldest(self, queue: asyncio.Queue, item, audio: bool = False) -> None:
        try:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                with self._lock:
                    if audio:
                        self._audio_dropped += 1
                    else:
                        self._video_dropped += 1
            queue.put_nowait(item)
        except Exception:
            pass


class MediaHubRegistry:
    """Глобальный реестр hub'ов камер: (camera_id, source) -> CameraMediaHub.

    source='main' — основной RTSP-поток, source='analytics' — субпоток,
    который декодирует AnalyticsStream для детекции (его же можно смотреть).
    """

    _hubs: dict[tuple[int, str], CameraMediaHub] = {}
    _lock = threading.Lock()

    @classmethod
    def register(cls, hub: CameraMediaHub, source: str = 'main') -> None:
        with cls._lock:
            cls._hubs[(hub.camera_id, source)] = hub

    @classmethod
    def unregister(cls, camera_id: int, source: str = 'main') -> None:
        with cls._lock:
            cls._hubs.pop((camera_id, source), None)

    @classmethod
    def get(cls, camera_id: int, source: str = 'main') -> Optional[CameraMediaHub]:
        with cls._lock:
            return cls._hubs.get((camera_id, source))
