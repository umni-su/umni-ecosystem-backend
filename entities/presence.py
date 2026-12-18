#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Optional

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, Relationship

from entities.mixins.created_updated import TimeStampMixin
from entities.mixins.id_column import IdColumnMixin


class PresenceZoneBase:
    name: str = Field(
        index=True,
        nullable=False
    )
    description: Optional[str] = Field(
        default=None,
        nullable=True
    )
    location_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key="locations.id"
    )
    mode: str = Field(
        default="observe",
        index=True,
        nullable=False,
        description="observe | assist | quiet"
    )
    active: bool = Field(
        default=True,
        index=True,
        nullable=False
    )
    options: Optional[dict] = Field(
        sa_column=Column(JSON, nullable=True)
    )


class PresenceZoneEntity(
    TimeStampMixin,
    PresenceZoneBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'presence_zones'

    bindings: list["PresenceBindingEntity"] = Relationship(
        back_populates="zone",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )
    rules: list["PresenceRuleEntity"] = Relationship(
        back_populates="zone",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )
    aliases: list["PresenceZoneAliasEntity"] = Relationship(
        back_populates="zone",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )


class PresenceZoneAliasBase:
    zone_id: int = Field(
        index=True,
        nullable=False,
        foreign_key="presence_zones.id",
        ondelete="CASCADE"
    )
    alias: str = Field(
        nullable=False,
        max_length=255
    )
    normalized: str = Field(
        index=True,
        nullable=False,
        max_length=255
    )
    is_builtin: bool = Field(
        default=False,
        nullable=False
    )


class PresenceZoneAliasEntity(
    TimeStampMixin,
    PresenceZoneAliasBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'presence_zone_aliases'
    __table_args__ = (
        UniqueConstraint('zone_id', 'normalized', name='uq_presence_zone_alias'),
    )

    zone: PresenceZoneEntity | None = Relationship(
        back_populates="aliases"
    )


class PresenceBindingBase:
    zone_id: int = Field(
        index=True,
        nullable=False,
        foreign_key="presence_zones.id",
        ondelete="CASCADE"
    )
    camera_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key="cameras.id",
        ondelete="CASCADE"
    )
    area_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key="camera_areas.id",
        ondelete="CASCADE"
    )
    sensor_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key="device_sensors.id",
        ondelete="CASCADE"
    )
    device_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key="devices.id",
        ondelete="CASCADE"
    )
    role: str = Field(
        index=True,
        nullable=False,
        default="presence"
    )
    active: bool = Field(
        default=True,
        index=True,
        nullable=False
    )
    settings: Optional[dict] = Field(
        sa_column=Column(JSON, nullable=True)
    )


class PresenceBindingEntity(
    TimeStampMixin,
    PresenceBindingBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'presence_bindings'
    __table_args__ = (
        UniqueConstraint(
            'zone_id', 'role', 'camera_id', 'area_id', 'sensor_id', 'device_id',
            name='uq_presence_binding_target'
        ),
    )

    zone: PresenceZoneEntity | None = Relationship(
        back_populates="bindings"
    )


class PresenceRuleBase:
    zone_id: int = Field(
        index=True,
        nullable=False,
        foreign_key="presence_zones.id",
        ondelete="CASCADE"
    )
    name: str = Field(
        index=True,
        nullable=False
    )
    trigger: str = Field(
        index=True,
        nullable=False
    )
    conditions: Optional[dict] = Field(
        sa_column=Column(JSON, nullable=True)
    )
    actions: Optional[list[dict]] = Field(
        sa_column=Column(JSON, nullable=True)
    )
    enabled: bool = Field(
        default=True,
        index=True,
        nullable=False
    )


class PresenceRuleEntity(
    TimeStampMixin,
    PresenceRuleBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'presence_rules'

    zone: PresenceZoneEntity | None = Relationship(
        back_populates="rules"
    )
