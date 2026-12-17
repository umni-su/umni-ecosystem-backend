#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Benchmark детектора движения на синтетическом кадре без камеры и БД.
#  Запуск: .\.venv\Scripts\python.exe bin\scripts\benchmark_detection.py
"""Микробенчмарк ROITracker (детекция движения) на синтетическом потоке.

Показывает среднее/95-й перцентиль время одной детекции и оценку
нагрузки на камеру при частоте 1 детекция/сек.
"""

import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from entities.enums.camera_protocol_enum import CameraProtocolEnum  # noqa: E402
from models.camera_area_model import CameraAreaBaseModel  # noqa: E402
from models.camera_model import CameraModelWithRelations  # noqa: E402
from services.cameras.classes.roi_tracker import ROITracker  # noqa: E402
from services.cameras.models.roi_settings import ROISettings  # noqa: E402

WIDTH, HEIGHT = 640, 360
FRAMES = 40


def make_frame(index: int) -> np.ndarray:
    frame = np.full((HEIGHT, WIDTH, 3), 40, dtype=np.uint8)
    cv2.rectangle(frame, (0, 0), (WIDTH, HEIGHT // 2), (70, 70, 70), -1)
    x = 40 + (index * 12) % (WIDTH - 120)
    y = 100 + (index * 5) % (HEIGHT - 160)
    cv2.rectangle(frame, (x, y), (x + 60, y + 80), (220, 220, 220), -1)
    return frame


def main() -> None:
    area = CameraAreaBaseModel(
        id=1,
        name='bench',
        camera_id=1,
        color='#29B3A85A',
        points=[[10, 10], [WIDTH - 10, 10], [WIDTH - 10, HEIGHT - 10], [10, HEIGHT - 10]],
        options=ROISettings(enabled=True, sensitivity=1.4, min_area=100),
    )
    camera = CameraModelWithRelations(
        id=1,
        storage_id=1,
        name='bench-camera',
        protocol=CameraProtocolEnum.RTSP,
        areas=[area],
    )
    tracker = ROITracker(camera=camera)

    timings: list[float] = []
    for index in range(FRAMES):
        frame = make_frame(index)
        original = frame.copy()
        started = time.perf_counter()
        tracker.detect_changes(frame, original)
        timings.append((time.perf_counter() - started) * 1000.0)

    avg_ms = statistics.mean(timings)
    p95_ms = statistics.quantiles(timings, n=20)[18] if len(timings) > 1 else avg_ms
    print(f'Кадр: {WIDTH}x{HEIGHT}, ROI: 1, итераций: {FRAMES}')
    print(f'Детекция: avg={avg_ms:.2f} ms, p95={p95_ms:.2f} ms, max={max(timings):.2f} ms')
    print(f'Оценка при 1 детекции/сек: {avg_ms:.1f} ms CPU на камеру за секунду')


if __name__ == '__main__':
    main()
