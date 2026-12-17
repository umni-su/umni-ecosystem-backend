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

import os

import cv2
import numpy as np

_NO_SIGNAL_RAW: np.ndarray | None = None
_NO_SIGNAL_CACHE: dict[int, np.ndarray] = {}


def resize_width(frame: np.ndarray, width: int) -> np.ndarray:
    """Уменьшает кадр до заданной ширины с сохранением пропорций."""
    height, src_width = frame.shape[:2]
    if src_width <= width:
        return frame
    ratio = width / float(src_width)
    return cv2.resize(frame, (width, max(1, int(height * ratio))), interpolation=cv2.INTER_AREA)


def get_no_signal_frame(width: int) -> np.ndarray:
    """Возвращает кэшированную заглушку «нет сигнала» (копию, чтобы её можно было рисовать)."""
    global _NO_SIGNAL_RAW

    width = max(16, int(width))
    cached = _NO_SIGNAL_CACHE.get(width)
    if cached is not None:
        return cached.copy()

    try:
        if _NO_SIGNAL_RAW is None:
            path = os.path.abspath('static/images/no-signal.jpg')
            _NO_SIGNAL_RAW = cv2.imread(path)
        if _NO_SIGNAL_RAW is not None:
            frame = resize_width(_NO_SIGNAL_RAW, width)
        else:
            frame = np.zeros((int(width * 9 / 16), width, 3), dtype=np.uint8)
    except Exception:
        frame = np.zeros((int(width * 9 / 16), width, 3), dtype=np.uint8)

    _NO_SIGNAL_CACHE[width] = frame
    return frame.copy()
