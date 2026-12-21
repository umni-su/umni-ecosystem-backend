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

import threading
import time
from collections import deque
from typing import Any

import psutil


class CameraMetricsService:
    """Периодический сбор CPU/RAM по потокам камер (история в памяти)."""

    sample_interval = 1.0
    max_points = 600  # 10 минут при интервале 1 секунда

    _lock = threading.RLock()
    _history: dict[int, deque] = {}
    _latest: dict[int, dict[str, Any]] = {}
    _stop_event = threading.Event()
    _thread: threading.Thread | None = None

    @classmethod
    def start(cls) -> None:
        with cls._lock:
            if cls._thread is not None and cls._thread.is_alive():
                return
            cls._stop_event.clear()
            cls._thread = threading.Thread(
                target=cls._loop,
                name='camera-metrics',
                daemon=True,
            )
            cls._thread.start()

    @classmethod
    def stop(cls) -> None:
        cls._stop_event.set()
        thread = cls._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        with cls._lock:
            cls._thread = None

    @classmethod
    def latest(cls, camera_id: int) -> dict[str, Any] | None:
        with cls._lock:
            point = cls._latest.get(camera_id)
            return dict(point) if point else None

    @classmethod
    def forget(cls, camera_id: int) -> None:
        with cls._lock:
            cls._history.pop(camera_id, None)
            cls._latest.pop(camera_id, None)

    @classmethod
    def get_history(cls, camera_id: int, minutes: int = 10) -> list[dict[str, Any]]:
        cutoff_ms = int((time.time() - max(1, minutes) * 60) * 1000)
        with cls._lock:
            history = cls._history.get(camera_id)
            if not history:
                return []
            return [dict(point) for point in history if point.get('t', 0) >= cutoff_ms]

    @classmethod
    def _loop(cls) -> None:
        try:
            process = psutil.Process()
        except Exception:
            return
        process.cpu_percent(interval=None)
        prev_threads: dict[int, float] = {}
        prev_mono: float | None = None

        while not cls._stop_event.is_set():
            started = time.monotonic()
            try:
                cls._sample(process, prev_threads, prev_mono, started)
                prev_mono = started
            except Exception:
                pass
            remaining = max(0.05, cls.sample_interval - (time.monotonic() - started))
            cls._stop_event.wait(remaining)

    @classmethod
    def _sample(cls, process, prev_threads: dict[int, float], prev_mono: float | None, mono_now: float) -> None:
        try:
            rss_mb = round(process.memory_info().rss / (1024 * 1024), 2)
        except Exception:
            rss_mb = 0.0
        try:
            process_cpu = round(process.cpu_percent(interval=None), 2)
        except Exception:
            process_cpu = 0.0

        thread_cpu: dict[int, float] = {}
        current_threads: dict[int, float] = {}
        try:
            for thread in process.threads():
                total = float(thread.user_time) + float(thread.system_time)
                current_threads[thread.id] = total
        except Exception:
            pass
        if prev_mono is not None and mono_now > prev_mono:
            elapsed = mono_now - prev_mono
            for tid, total in current_threads.items():
                prev = prev_threads.get(tid)
                if prev is None:
                    continue
                thread_cpu[tid] = max(0.0, (total - prev) / elapsed * 100.0)
        prev_threads.clear()
        prev_threads.update(current_threads)

        from services.cameras.classes.stream_registry import StreamRegistry
        streams = StreamRegistry.get_all_streams()
        now_ms = int(time.time() * 1000)
        samples: dict[int, dict[str, Any]] = {}
        for stream in streams:
            try:
                thread_ids = stream.get_thread_ids()
                cam_cpu = round(sum(thread_cpu.get(tid, 0.0) for tid in thread_ids), 2)
                memory_mb = round(stream.memory_estimate_bytes() / (1024 * 1024), 3)
                viewers = 0
                for hub in (getattr(stream, 'media_hub', None), getattr(stream, 'analytics_hub', None)):
                    if hub is not None:
                        viewers += hub.video_subscriber_count()
                point = {
                    't': now_ms,
                    'cpu': cam_cpu,
                    'process_cpu': process_cpu,
                    'memory': memory_mb,
                    'rss': rss_mb,
                    'fps': round(float(getattr(stream, 'fps', 0.0)), 2),
                    'detection_ms': round(float(getattr(stream, 'detection_ms_avg', 0.0)), 2),
                    'viewers': viewers,
                }
                samples[stream.id] = point
            except Exception:
                continue

        with cls._lock:
            for camera_id, point in samples.items():
                history = cls._history.get(camera_id)
                if history is None:
                    history = deque(maxlen=cls.max_points)
                    cls._history[camera_id] = history
                history.append(point)
                cls._latest[camera_id] = point
            # Убираем историю удалённых камер, чтобы не копить память
            known = {stream.id for stream in streams}
            for camera_id in list(cls._history.keys()):
                if camera_id not in known:
                    cls._history.pop(camera_id, None)
                    cls._latest.pop(camera_id, None)
