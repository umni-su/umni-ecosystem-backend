#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

from enum import StrEnum


class BackupStatus(StrEnum):
    PENDING = 'pending'
    RUNNING = 'running'
    SUCCESS = 'success'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


class BackupTrigger(StrEnum):
    MANUAL = 'manual'
    SCHEDULE = 'schedule'


class BackupPreset(StrEnum):
    FULL = 'full'
    CUSTOM = 'custom'
