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
from typing import Optional, TYPE_CHECKING

from sqlalchemy import Index
from sqlmodel import Field, Relationship

from entities.mixins.created_updated import TimeStampMixin
from entities.mixins.id_column import IdColumnMixin

if TYPE_CHECKING:
    from entities.sensor_entity import SensorEntity


class SensorHistoryBase:
    sensor_id: int | None = Field(
        default=None,
        foreign_key="device_sensors.id",
        ondelete="CASCADE"
    )
    value: str = Field(
        nullable=True
    )


class SensorHistory(
    TimeStampMixin,
    SensorHistoryBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'device_sensors_history'
    __table_args__ = (
        Index('ix_device_sensors_history_sensor_created', 'sensor_id', 'created'),
        Index('ix_device_sensors_history_created', 'created'),
    )

    sensor: Optional["SensorEntity"] = Relationship(
        back_populates="history"
    )
