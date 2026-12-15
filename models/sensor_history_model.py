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

from datetime import datetime
from typing import Literal, Optional, Union
from pydantic import BaseModel


class SensorHistoryModel(BaseModel):
    id: int
    sensor_id: int
    value: str
    created: datetime


class SensorHistoryChartModel(BaseModel):
    value: str
    created: datetime


class SearchHistoryModel(BaseModel):
    """Запрос истории сенсора. Без range бэкенд берёт окно по последним данным."""
    id: Optional[int] = None
    range: Optional[tuple[datetime, datetime]] = None


class SensorHistoryPoint(BaseModel):
    """Точка графика: t — epoch в миллисекундах."""
    t: int
    v: Optional[Union[float, int, str]] = None
    min: Optional[float] = None
    max: Optional[float] = None


class SensorHistorySensor(BaseModel):
    id: int
    name: Optional[str] = None
    unit: Optional[str] = None
    role: Optional[str] = None
    icon: Optional[str] = None
    kind: Literal['numeric', 'binary', 'enum', 'color', 'unsupported'] = 'unsupported'
    categories: Optional[list[str]] = None


class SensorHistoryStats(BaseModel):
    min: Optional[float] = None
    max: Optional[float] = None
    avg: Optional[float] = None
    last: Optional[Union[float, int, str]] = None
    count: int = 0


class SensorHistoryRange(BaseModel):
    start: datetime
    end: datetime


class SensorHistoryResponse(BaseModel):
    sensor: SensorHistorySensor
    range: SensorHistoryRange
    stats: SensorHistoryStats
    points: list[SensorHistoryPoint] = []
    aggregated: bool = False
    bucket_seconds: Optional[int] = None
