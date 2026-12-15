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

from enum import Enum


class ROIEventType(Enum):
    MOTION_START = 1
    MOTION_END = 2
    ROI_DETECT_START = 3
    ROI_DETECT_END = 4
    STATIC_VIDEO = 5
    STATIC_SCREENSHOT = 6
    RULE_SCREENSHOT = 7
    RULE_RECORD = 8
