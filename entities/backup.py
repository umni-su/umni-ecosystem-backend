#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

from datetime import datetime
from typing import Optional

from sqlalchemy import JSON
from sqlmodel import DateTime, Field, BIGINT

from entities.mixins.created_updated import TimeStampMixin
from entities.mixins.id_column import IdColumnMixin


class BackupScheduleBase:
    name: str = Field(nullable=False)
    enabled: bool = Field(default=True, index=True)
    storage_id: int = Field(nullable=False, index=True, foreign_key='storages.id')
    preset: str = Field(default='full', nullable=False)
    selection: Optional[dict] = Field(sa_type=JSON, default=None, nullable=True)
    frequency: str = Field(default='DAY', nullable=False)
    interval: int = Field(default=1, nullable=False)
    at_time: Optional[str] = Field(default=None, nullable=True)
    compression_level: int = Field(default=3, nullable=False)
    retention_keep: Optional[int] = Field(default=10, nullable=True)
    retention_days: Optional[int] = Field(default=30, nullable=True)


class BackupScheduleEntity(
    TimeStampMixin,
    BackupScheduleBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'backup_schedules'


class BackupBase:
    schedule_id: Optional[int] = Field(
        default=None,
        index=True,
        nullable=True,
        foreign_key='backup_schedules.id',
        ondelete='SET NULL'
    )
    storage_id: int = Field(nullable=False, index=True, foreign_key='storages.id')
    trigger: str = Field(default='manual', nullable=False)
    preset: str = Field(default='full', nullable=False)
    selection: Optional[dict] = Field(sa_type=JSON, default=None, nullable=True)
    status: str = Field(default='pending', index=True, nullable=False)
    address: Optional[str] = Field(default=None, nullable=True)
    size_bytes: Optional[int] = Field(default=None, nullable=True, sa_type=BIGINT)
    checksum_sha256: Optional[str] = Field(default=None, nullable=True)
    format_version: int = Field(default=1, nullable=False)
    error: Optional[str] = Field(default=None, nullable=True)
    started_at: Optional[datetime] = Field(default=None, nullable=True, sa_type=DateTime)
    finished_at: Optional[datetime] = Field(default=None, nullable=True, sa_type=DateTime)
    duration_ms: Optional[int] = Field(default=None, nullable=True)
    stats: Optional[dict] = Field(sa_type=JSON, default=None, nullable=True)


class BackupEntity(
    TimeStampMixin,
    BackupBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'backups'
