# Copyright (C) 2025 Mikhail Sazanov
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

from pydantic import BaseModel, Field


class CameraStreamModel(BaseModel):
    name: str = Field(...)
    camera_id: int = Field(...)
    stopped: bool = Field(...)
    need_restart: bool = Field(...)
    capture_error: bool = Field(default=False)
    # Диагностика: поток открыт и не остановлен
    running: bool = Field(default=False)
    # Идёт запись видео в файл
    recording: bool = Field(default=False)
    # Есть свежие кадры (не старше CameraStream.heartbeat_timeout)
    has_live_frame: bool = Field(default=False)
    # Секунды с последнего кадра; None, если кадров ещё не было
    last_frame_age_sec: float | None = Field(default=None)
    need_skip: bool = Field(default=False)
    # Метрики потока для диагностики и UI
    fps: float = Field(default=0.0)
    width: int | None = Field(default=None)
    height: int | None = Field(default=None)
    video_codec: str | None = Field(default=None)
    viewers: int = Field(default=0)
    frames_decoded: int = Field(default=0)
    detection_ms_last: float = Field(default=0.0)
    detection_ms_avg: float = Field(default=0.0)
    recording_copy: bool = Field(default=False)
    uptime_sec: float = Field(default=0.0)
    analytics_source: str | None = Field(default=None)
    cpu_percent: float = Field(default=0.0)
    memory_mb: float = Field(default=0.0)
