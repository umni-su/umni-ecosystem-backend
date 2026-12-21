#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from enum import Enum

from pydantic import BaseModel, Field

from classes.l10n.l10n import _
from classes.widgets.base import (
    WidgetContext,
    WidgetOptions,
    WidgetProvider,
    WidgetUnavailableError,
)
from services.systeminfo.systeminfo_service import SysteminfoService


class SystemMetricEnum(str, Enum):
    CPU = 'cpu'
    MEMORY = 'memory'
    SWAP = 'swap'
    NETWORK = 'network'


class SystemMetricOptions(WidgetOptions):
    metric: SystemMetricEnum = Field(default=SystemMetricEnum.CPU, description='Metric')
    points: int = Field(default=60, ge=10, le=300, description='Points in history')


class SystemDisksOptions(WidgetOptions):
    pass


class SystemOverviewOptions(WidgetOptions):
    pass


def _series(values: list[float], timestamps: list[int], limit: int) -> list[dict]:
    if not values:
        return []
    result = []
    for index, value in enumerate(values):
        timestamp = timestamps[index] if index < len(timestamps) else 0
        result.append({'t': timestamp, 'v': value})
    return result[-limit:]


def _format_bytes(value: float | int | None) -> str:
    if value is None:
        return '—'
    number = float(value)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if abs(number) < 1024 or unit == 'TB':
            return f"{number:.1f} {unit}" if unit != 'B' else f"{int(number)} B"
        number /= 1024
    return '—'


def _format_duration(seconds: int) -> str:
    days, remainder = divmod(max(int(seconds), 0), 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, _ = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return ' '.join(parts)


class SystemMetricProvider(WidgetProvider):
    type = 'core.system.metric'
    title = 'System metric'
    description = 'CPU, RAM, swap or network usage history'
    category = 'system'
    render = 'series'
    icon = 'mdi-chart-line'
    options_model = SystemMetricOptions
    refresh_ms = 2000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        info = SysteminfoService.info
        if info is None:
            raise WidgetUnavailableError('System info is not available yet')
        if options.metric == SystemMetricEnum.NETWORK:
            net = info.net
            timestamps = net.timestamps if net else []
            received = _series(net.received_values if net else [], timestamps, options.points)
            sent = _series(net.sent_values if net else [], timestamps, options.points)
            return {
                'title': 'Network',
                'points': received,
                'value': round(float(net.received_rate if net else 0), 2),
                'unit': 'bytes/s',
                'axis_min': 0,
                'series': [
                    {
                        'name': _('Download'),
                        'points': received,
                        'unit': 'bytes/s',
                        'axis': 'left',
                        'color': '#3b82f6',
                    },
                    {
                        'name': _('Upload'),
                        'points': sent,
                        'unit': 'bytes/s',
                        'axis': 'left',
                        'color': '#10b981',
                    },
                ],
            }
        if options.metric == SystemMetricEnum.CPU:
            values = info.cpu.values
            timestamps = info.cpu.timestamps
            current = info.cpu.last
        elif options.metric == SystemMetricEnum.MEMORY:
            memory = info.memory.virtual
            values = memory.values if memory else []
            timestamps = memory.timestamps if memory else []
            current = memory.percent if memory else 0.0
        else:
            memory = info.memory.swap
            values = memory.values if memory else []
            timestamps = memory.timestamps if memory else []
            current = memory.percent if memory else 0.0
        points = _series(values, timestamps, options.points)
        metric_titles = {
            SystemMetricEnum.CPU: 'CPU',
            SystemMetricEnum.MEMORY: 'RAM',
            SystemMetricEnum.SWAP: 'Swap',
        }
        result = {
            'title': metric_titles[options.metric],
            'points': points,
            'value': round(float(current or 0), 2),
            'unit': '%',
            'axis_min': 0,
            'axis_max': 100,
        }
        if options.metric == SystemMetricEnum.MEMORY:
            app_points = _series(
                SysteminfoService.process_memory_values,
                SysteminfoService.process_memory_timestamps,
                options.points,
            )
            result['series'] = [
                {
                    'name': _('System'),
                    'points': points,
                    'unit': '%',
                    'axis': 'left',
                    'color': '#3b82f6',
                },
                {
                    'name': _('Application'),
                    'points': app_points,
                    'unit': 'bytes',
                    'axis': 'right',
                    'color': '#f59e0b',
                },
            ]
        return result


class SystemDisksProvider(WidgetProvider):
    type = 'core.system.disks'
    title = 'System disks'
    description = 'Disk partitions usage'
    category = 'system'
    render = 'table'
    icon = 'mdi-harddisk'
    options_model = SystemDisksOptions
    refresh_ms = 5000
    cache_ttl_ms = 2000
    default_w = 6
    default_h = 3
    min_w = 4
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        info = SysteminfoService.info
        if info is None:
            raise WidgetUnavailableError('System info is not available yet')
        rows = []
        for disk in info.disks:
            stat = disk.stat
            if stat is None or not stat.total:
                continue
            rows.append({
                'device': disk.device or disk.mountpoint,
                'mount': disk.mountpoint,
                'used': stat.used,
                'total': stat.total,
                'usage': round(100 * stat.used / stat.total, 1),
            })
        return {
            'columns': [
                {'key': 'device', 'label': 'Device'},
                {'key': 'mount', 'label': 'Mount'},
                {'key': 'used', 'label': 'Used', 'format': 'bytes'},
                {'key': 'total', 'label': 'Total', 'format': 'bytes'},
                {'key': 'usage', 'label': 'Usage', 'format': 'progress'},
            ],
            'rows': rows,
        }


class SystemOverviewProvider(WidgetProvider):
    type = 'core.system.overview'
    title = 'System overview'
    description = 'Host, uptime, load, memory and network rates'
    category = 'system'
    render = 'table'
    icon = 'mdi-monitor-dashboard'
    options_model = SystemOverviewOptions
    refresh_ms = 5000
    cache_ttl_ms = 1000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        info = SysteminfoService.info
        if info is None:
            raise WidgetUnavailableError('System info is not available yet')
        memory = info.memory.virtual
        load = ' / '.join(f"{value:.2f}" for value in info.load_avg) or '—'
        net = info.net
        net_text = '—'
        if net is not None:
            net_text = f"↑ {_format_bytes(net.sent_rate)}/s  ↓ {_format_bytes(net.received_rate)}/s"
        rows = [
            {'metric': 'Host', 'value': info.hostname or '—'},
            {'metric': 'Platform', 'value': info.platform or '—'},
            {'metric': 'Uptime', 'value': _format_duration(info.uptime)},
            {'metric': 'CPU cores', 'value': str(info.cpu.cores)},
            {'metric': 'Load average', 'value': load},
            {
                'metric': 'RAM',
                'value': (
                    f"{_format_bytes(memory.used)} / {_format_bytes(memory.total)} "
                    f"({memory.percent:.1f}%)"
                    if memory else '—'
                ),
            },
            {'metric': 'Application RAM', 'value': _format_bytes(info.process_memory)},
            {'metric': 'Network', 'value': net_text},
        ]
        return {
            'columns': [
                {'key': 'metric', 'label': 'Metric'},
                {'key': 'value', 'label': 'Value'},
            ],
            'rows': rows,
        }
