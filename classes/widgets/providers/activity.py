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

from datetime import datetime, timedelta
from enum import Enum

from pydantic import BaseModel, Field

from classes.widgets.base import (
    WidgetContext,
    WidgetOptions,
    WidgetProvider,
    WidgetUnavailableError,
)


class LogLevelOption(str, Enum):
    ANY = 'ANY'
    ERROR = 'ERROR'
    WARNING = 'WARNING'
    INFO = 'INFO'


class LogsFeedOptions(WidgetOptions):
    level: LogLevelOption = Field(default=LogLevelOption.ERROR, description='Log level')
    limit: int = Field(default=8, ge=1, le=50, description='Number of entries')


class BackupsStatusOptions(WidgetOptions):
    limit: int = Field(default=5, ge=1, le=20, description='Number of entries')


class PluginsStatusOptions(WidgetOptions):
    pass


class CameraPreviewOptions(WidgetOptions):
    camera_id: int = Field(
        description='Camera',
        json_schema_extra={'source': 'cameras'}
    )
    width: int = Field(default=320, ge=160, le=1280, description='Preview width')


class SensorSeriesOptions(WidgetOptions):
    sensor_id: int = Field(
        description='Sensor',
        json_schema_extra={'source': 'sensors'}
    )
    hours: int = Field(default=24, ge=1, le=168, description='History window, hours')


class LogsFeedProvider(WidgetProvider):
    type = 'core.logs.feed'
    title = 'Recent logs'
    description = 'Latest log entries by level'
    category = 'activity'
    render = 'feed'
    icon = 'mdi-text-box-outline'
    options_model = LogsFeedOptions
    refresh_ms = 5000
    cache_ttl_ms = 3000
    default_w = 6
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from sqlmodel import col, select

        from database.session import read_session
        from entities.log_entry import LogEntity

        items = []
        with read_session() as session:
            query = select(LogEntity)
            if options.level != LogLevelOption.ANY:
                query = query.where(col(LogEntity.level) == options.level.value)
            query = query.order_by(col(LogEntity.timestamp).desc()).limit(options.limit)
            for entry in session.exec(query).all():
                timestamp = entry.timestamp
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.astimezone().replace(tzinfo=None)
                items.append({
                    'id': entry.id,
                    'title': entry.message,
                    'level': (entry.level or 'info').lower(),
                    'time': int(timestamp.timestamp() * 1000),
                    'meta': entry.logger_type,
                })
        return {'items': items}


class BackupsStatusProvider(WidgetProvider):
    type = 'core.backups.status'
    title = 'Recent backups'
    description = 'Latest backup runs and their status'
    category = 'activity'
    render = 'table'
    icon = 'mdi-backup-restore'
    options_model = BackupsStatusOptions
    refresh_ms = 10000
    cache_ttl_ms = 5000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from models.pagination_model import PageParams
        from repositories.backup_repository import BackupRepository
        from repositories.storage_repository import StorageRepository

        page = BackupRepository.list_backups(PageParams(page=1, size=options.limit))
        storages = {storage.id: storage.name for storage in StorageRepository.get_storages()}
        rows = []
        for backup in page.items:
            timestamp = backup.created
            if timestamp is not None and timestamp.tzinfo is not None:
                timestamp = timestamp.astimezone().replace(tzinfo=None)
            rows.append({
                'time': int(timestamp.timestamp() * 1000) if timestamp else None,
                'status': backup.status,
                'storage': storages.get(backup.storage_id, f"#{backup.storage_id}"),
                'preset': backup.preset,
                'size': backup.size_bytes,
            })
        return {
            'columns': [
                {'key': 'time', 'label': 'Time', 'format': 'datetime'},
                {'key': 'status', 'label': 'Status', 'format': 'severity'},
                {'key': 'storage', 'label': 'Storage'},
                {'key': 'size', 'label': 'Size', 'format': 'bytes'},
            ],
            'rows': rows,
        }


class PluginsStatusProvider(WidgetProvider):
    type = 'core.plugins.status'
    title = 'Plugins'
    description = 'Plugin states and versions'
    category = 'plugins'
    render = 'table'
    icon = 'mdi-puzzle-outline'
    options_model = PluginsStatusOptions
    refresh_ms = 10000
    cache_ttl_ms = 5000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from repositories.plugin_repository import PluginRepository

        rows = []
        for plugin in PluginRepository.get_plugins():
            rows.append({
                'name': plugin.display_name or plugin.name,
                'version': plugin.version,
                'status': plugin.status,
                'active': bool(plugin.active),
            })
        return {
            'columns': [
                {'key': 'name', 'label': 'Plugin'},
                {'key': 'version', 'label': 'Version'},
                {'key': 'status', 'label': 'Status', 'format': 'severity'},
                {'key': 'active', 'label': 'Active', 'format': 'online'},
            ],
            'rows': rows,
        }


class CameraPreviewProvider(WidgetProvider):
    type = 'core.camera.preview'
    title = 'Camera preview'
    description = 'Low resolution camera cover'
    category = 'cameras'
    render = 'image'
    icon = 'mdi-cctv'
    options_model = CameraPreviewOptions
    refresh_ms = 5000
    cache_ttl_ms = 5000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 3
    permissions = ('cameras:view',)

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from repositories.camera_repository import CameraRepository

        camera = CameraRepository.get_camera(options.camera_id)
        if camera is None:
            raise WidgetUnavailableError('Camera not found')
        return {
            'title': camera.name,
            'camera_id': camera.id,
            'camera_name': camera.name,
            'online': bool(camera.online),
            'width': options.width,
            'refresh_ms': 10000,
            'url': f"/api/cameras/{camera.id}/cover",
            'link': {'type': 'camera', 'id': camera.id},
        }


class SensorSeriesProvider(WidgetProvider):
    type = 'core.sensor.series'
    title = 'Sensor history'
    description = 'Sensor value history chart'
    category = 'sensors'
    render = 'series'
    icon = 'mdi-chart-timeline-variant'
    options_model = SensorSeriesOptions
    refresh_ms = 15000
    cache_ttl_ms = 10000
    default_w = 4
    default_h = 3
    min_w = 3
    min_h = 2

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> dict:
        from classes.charts.chart_sensor_history import SensorHistoryChart
        from models.sensor_history_model import SearchHistoryModel
        from repositories.sensor_repository import SensorRepository

        sensor = SensorRepository.get_sensor(options.sensor_id)
        if sensor is None:
            raise WidgetUnavailableError('Sensor not found')
        end = datetime.now()
        start = end - timedelta(hours=options.hours)
        history = SensorHistoryChart(sensor).build(SearchHistoryModel(range=(start, end)))
        points = []
        for point in history.points:
            value = point.v
            if isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    value = None
            points.append({
                't': point.t / 1000,
                'v': value,
                'min': point.min,
                'max': point.max,
            })
        result = {
            'title': sensor.visible_name or sensor.name or f'#{sensor.id}',
            'points': points,
            'value': history.stats.last,
            'unit': sensor.unit or '',
            'stats': {
                'min': history.stats.min,
                'max': history.stats.max,
                'avg': history.stats.avg,
                'count': history.stats.count,
            },
            'aggregated': history.aggregated,
            'sensor': {
                'id': sensor.id,
                'device_id': sensor.device_id,
                'name': sensor.visible_name or sensor.name or f'#{sensor.id}',
                'type': getattr(sensor.type, 'value', sensor.type),
                'ui_component': sensor.ui_component,
                'unit': sensor.unit,
                'icon': sensor.icon or sensor.type_icon,
                'value': sensor.value,
                'options': sensor.options or {},
                'writable': bool(sensor.writable),
            },
        }
        if sensor.device_id:
            result['link'] = {'type': 'device', 'id': sensor.device_id}
        return result
