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

import json
import time
from datetime import datetime
from threading import RLock
from typing import Any

from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.permissions.permission_manager import permission_manager
from classes.widgets.base import WidgetContext, WidgetUnavailableError, build_options_schema
from classes.widgets.registry import widget_registry
from models.dashboard_model import (
    DashboardDataRequestModel,
    DashboardModel,
    DashboardWidgetCreateModel,
    DashboardWidgetModel,
    DashboardWidgetUpdateModel,
)
from repositories.dashboard_repository import DashboardRepository


def _overlaps(a: dict, b: dict) -> bool:
    return (
        a['x'] < b['x'] + b['w'] and a['x'] + a['w'] > b['x'] and
        a['y'] < b['y'] + b['h'] and a['y'] + a['h'] > b['y']
    )


class DashboardService:
    _cache: dict[tuple, tuple[float, Any, datetime]] = {}
    _cache_lock = RLock()

    @staticmethod
    def get_permissions(user) -> set[str]:
        try:
            return permission_manager.get_user_permissions(user.id)
        except Exception as e:
            Logger.err(f"Failed to load user permissions: {e}", LoggerType.APP)
            return set()

    @staticmethod
    def can_manage(permissions: set[str]) -> bool:
        return 'dashboards:manage' in permissions

    @staticmethod
    def normalize_slug(value: str) -> str:
        return (value or '').strip().lower().replace(' ', '-')

    @classmethod
    def descriptor_allowed(cls, descriptor, permissions: set[str]) -> bool:
        return all(permission in permissions for permission in descriptor.permissions)

    @classmethod
    def serialize_descriptor(cls, descriptor) -> dict:
        schema = build_options_schema(descriptor.options_model)
        return {
            'type': descriptor.type,
            'title': _(descriptor.title),
            'description': _(descriptor.description),
            'category': descriptor.category,
            'render': descriptor.render,
            'icon': descriptor.icon,
            'refresh_ms': descriptor.refresh_ms,
            'default_w': descriptor.default_w,
            'default_h': descriptor.default_h,
            'min_w': descriptor.min_w,
            'min_h': descriptor.min_h,
            'permissions': list(descriptor.permissions),
            'plugin': descriptor.plugin,
            'options_schema': schema,
        }

    @classmethod
    def catalog(cls, permissions: set[str]) -> list[dict]:
        result = []
        for descriptor in widget_registry.descriptors():
            if not cls.descriptor_allowed(descriptor, permissions):
                continue
            result.append(cls.serialize_descriptor(descriptor))
        result.sort(key=lambda item: (item['category'], item['title'].lower()))
        return result

    @classmethod
    def validate_options(cls, widget_type: str, options: dict | None) -> tuple[Any, dict]:
        entry = widget_registry.get(widget_type)
        if entry is None:
            raise ValueError(f"Unknown widget type: {widget_type}")
        descriptor, _provider = entry
        model = descriptor.options_model.model_validate(options or {})
        return descriptor, model.model_dump(mode='json')

    @classmethod
    def _find_free_slot(cls, widgets: list[DashboardWidgetModel], w: int, h: int) -> tuple[int, int]:
        max_y = max((widget.y + widget.h for widget in widgets), default=0)
        occupied = [
            {'x': widget.x, 'y': widget.y, 'w': widget.w, 'h': widget.h}
            for widget in widgets
        ]
        for y in range(0, max_y + 1):
            for x in range(0, 12 - w + 1):
                candidate = {'x': x, 'y': y, 'w': w, 'h': h}
                if not any(_overlaps(candidate, other) for other in occupied):
                    return x, y
        return 0, max_y

    @classmethod
    def create_widget(
            cls,
            dashboard_id: int,
            model: DashboardWidgetCreateModel,
    ) -> DashboardModel | None:
        dashboard = DashboardRepository.get_dashboard(dashboard_id)
        if dashboard is None:
            return None
        descriptor, options = cls.validate_options(model.type, model.options)
        w = model.w if model.w is not None else descriptor.default_w
        h = model.h if model.h is not None else descriptor.default_h
        w = max(descriptor.min_w, min(12, w))
        h = max(descriptor.min_h, h)
        if model.x is None or model.y is None:
            x, y = cls._find_free_slot(dashboard.widgets, w, h)
        else:
            x, y = model.x, model.y
        if x + w > 12:
            raise ValueError('Widget does not fit into the 12-column grid')
        return DashboardRepository.create_widget(
            dashboard_id=dashboard_id,
            widget_type=model.type,
            title=model.title,
            options=options,
            x=x,
            y=y,
            w=w,
            h=h,
            visible=model.visible,
            sort_order=model.sort_order,
        )

    @classmethod
    def update_widget(
            cls,
            dashboard_id: int,
            widget_id: int,
            model: DashboardWidgetUpdateModel,
    ) -> DashboardModel | None:
        dashboard = DashboardRepository.get_dashboard(dashboard_id)
        if dashboard is None:
            return None
        widget = next((item for item in dashboard.widgets if item.id == widget_id), None)
        if widget is None:
            return None
        fields = model.model_fields_set
        changes: dict[str, Any] = {}
        target_type = model.type if 'type' in fields and model.type else widget.type
        target_options = model.options if 'options' in fields else widget.options
        if 'type' in fields or 'options' in fields:
            entry = widget_registry.get(target_type)
            if 'type' in fields:
                if entry is None:
                    raise ValueError(f"Unknown widget type: {target_type}")
                _descriptor, options = cls.validate_options(target_type, target_options)
                changes['type'] = target_type
                changes['options'] = options
            elif entry is not None:
                _descriptor, options = cls.validate_options(target_type, target_options)
                changes['options'] = options
            else:
                changes['options'] = target_options or {}
        if 'title' in fields:
            changes['title'] = model.title

        layout_changed = any(name in fields for name in ('x', 'y', 'w', 'h', 'visible', 'sort_order'))
        if layout_changed:
            x = model.x if 'x' in fields and model.x is not None else widget.x
            y = model.y if 'y' in fields and model.y is not None else widget.y
            w = model.w if 'w' in fields and model.w is not None else widget.w
            h = model.h if 'h' in fields and model.h is not None else widget.h
            entry = widget_registry.get(target_type)
            if entry is not None:
                descriptor, _provider = entry
                w = max(descriptor.min_w, w)
                h = max(descriptor.min_h, h)
            if x + w > 12:
                raise ValueError('Widget does not fit into the 12-column grid')
            changes.update({'x': x, 'y': y, 'w': w, 'h': h})
            if 'visible' in fields and model.visible is not None:
                changes['visible'] = model.visible
            if 'sort_order' in fields and model.sort_order is not None:
                changes['sort_order'] = model.sort_order
        return DashboardRepository.update_widget(
            dashboard_id,
            widget_id,
            DashboardWidgetUpdateModel(**changes),
        )

    @classmethod
    def _cache_get(cls, key: tuple):
        with cls._cache_lock:
            entry = cls._cache.get(key)
            if entry is None:
                return None
            stored_at, data, updated_at = entry
            return data, updated_at

    @classmethod
    def _cache_put(cls, key: tuple, data: Any, updated_at: datetime) -> None:
        with cls._cache_lock:
            if len(cls._cache) > 256:
                cutoff = time.monotonic() - 60
                cls._cache = {
                    cache_key: cache_value
                    for cache_key, cache_value in cls._cache.items()
                    if cache_value[0] >= cutoff
                }
            cls._cache[key] = (time.monotonic(), data, updated_at)

    @classmethod
    def fetch_widget(cls, widget: DashboardWidgetModel, permissions: set[str]) -> dict:
        now = datetime.now()
        entry = widget_registry.get(widget.type)
        if entry is None:
            return {
                'widget_id': widget.id,
                'state': 'unavailable',
                'updated_at': now,
                'render': None,
                'refresh_ms': None,
                'error': 'Widget type is not available',
            }
        descriptor, provider = entry
        error_payload = {
            'widget_id': widget.id,
            'state': 'unavailable',
            'updated_at': now,
            'render': descriptor.render,
            'refresh_ms': descriptor.refresh_ms,
        }
        if not cls.descriptor_allowed(descriptor, permissions):
            return {**error_payload, 'error': 'Access denied'}
        try:
            options = descriptor.options_model.model_validate(widget.options or {})
            dumped = options.model_dump(mode='json')
        except Exception as e:
            Logger.err(f"Widget #{widget.id} options error: {e}", LoggerType.APP)
            return {**error_payload, 'state': 'error', 'error': 'Invalid widget options'}
        cache_key = (descriptor.type, id(provider), json.dumps(dumped, sort_keys=True, default=str))
        if descriptor.cache_ttl_ms > 0:
            cached = cls._cache_get(cache_key)
            if cached is not None:
                data, updated_at = cached
                if (datetime.now() - updated_at).total_seconds() * 1000 <= descriptor.cache_ttl_ms:
                    return {
                        'widget_id': widget.id,
                        'state': 'ok',
                        'updated_at': updated_at,
                        'render': descriptor.render,
                        'refresh_ms': descriptor.refresh_ms,
                        'data': data,
                    }
        try:
            data = provider.fetch(options, WidgetContext(permissions=permissions))
        except WidgetUnavailableError as e:
            return {**error_payload, 'error': str(e)}
        except Exception as e:
            Logger.err(f"Widget #{widget.id} ({descriptor.type}) data error: {e}", LoggerType.APP)
            return {**error_payload, 'state': 'error', 'error': 'Failed to load widget data'}
        updated_at = datetime.now()
        if descriptor.cache_ttl_ms > 0:
            cls._cache_put(cache_key, data, updated_at)
        return {
            'widget_id': widget.id,
            'state': 'ok',
            'updated_at': updated_at,
            'render': descriptor.render,
            'refresh_ms': descriptor.refresh_ms,
            'data': data,
        }

    @classmethod
    def fetch_dashboard_data(
            cls,
            dashboard: DashboardModel,
            request: DashboardDataRequestModel,
            permissions: set[str],
    ) -> list[dict]:
        widgets = dashboard.widgets or []
        if request.widget_ids is not None:
            allowed_ids = set(request.widget_ids)
            widgets = [widget for widget in widgets if widget.id in allowed_ids]
        return [cls.fetch_widget(widget, permissions) for widget in widgets]
