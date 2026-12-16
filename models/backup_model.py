#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


Selection = dict[str, dict[str, bool]]


class BackupScheduleBaseModel(BaseModel):
    name: str
    enabled: bool = True
    storage_id: int
    preset: str = 'full'
    selection: Selection | None = None
    frequency: str = 'DAY'
    interval: int = 1
    at_time: str | None = None
    compression_level: int = 3
    retention_keep: int | None = 10
    retention_days: int | None = 30


class BackupScheduleModel(BackupScheduleBaseModel):
    id: int
    created: datetime | None = None
    updated: datetime | None = None


class BackupCreateModel(BaseModel):
    storage_id: int
    preset: str = 'full'
    selection: Selection | None = None
    compression_level: int = 3
    schedule_id: int | None = None


class BackupModel(BaseModel):
    id: int
    schedule_id: int | None = None
    storage_id: int
    trigger: str
    preset: str
    selection: Selection | None = None
    status: str
    address: str | None = None
    size_bytes: int | None = None
    checksum_sha256: str | None = None
    format_version: int = 1
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    stats: dict[str, Any] | None = None
    created: datetime | None = None
    updated: datetime | None = None


class BackupRestoreModel(BaseModel):
    confirm: bool = False
    selection: Selection | None = None


class BackupComponentModel(BaseModel):
    id: str
    name: str
    description: str
    has_data: bool
    has_files: bool
    tables: list[str]
    depends_on: list[str] = []
