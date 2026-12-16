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

from threading import RLock
from typing import Any

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.widgets.base import WidgetDescriptor, WidgetProvider


class WidgetRegistry:
    """Реестр доступных типов виджетов дашборда.

    Дескрипторы — метаданные кода, экземпляры виджетов лежат в БД.
    Провайдеры плагинов регистрируются/удаляются вместе с жизненным циклом плагина.
    """
    _items: dict[str, tuple[WidgetDescriptor, Any]] = {}
    _lock = RLock()

    @classmethod
    def _provider_class(cls, provider: Any) -> type[WidgetProvider]:
        return provider if isinstance(provider, type) else provider.__class__

    @classmethod
    def _build_descriptor(
            cls,
            provider_class: type[WidgetProvider],
            type_override: str | None = None,
            plugin: str | None = None,
    ) -> WidgetDescriptor:
        widget_type = type_override or provider_class.type
        if not widget_type:
            raise ValueError(f"Widget provider {provider_class.__name__} must define type")
        return WidgetDescriptor(
            type=widget_type,
            title=provider_class.title or widget_type,
            description=provider_class.description or '',
            category=provider_class.category,
            render=provider_class.render,
            options_model=provider_class.options_model,
            icon=provider_class.icon,
            refresh_ms=provider_class.refresh_ms,
            cache_ttl_ms=provider_class.cache_ttl_ms,
            default_w=provider_class.default_w,
            default_h=provider_class.default_h,
            min_w=provider_class.min_w,
            min_h=provider_class.min_h,
            permissions=tuple(provider_class.permissions or ()),
            plugin=plugin,
        )

    @classmethod
    def register(
            cls,
            provider: Any,
            type_override: str | None = None,
            plugin: str | None = None,
            override: bool = False,
    ) -> WidgetDescriptor:
        provider_class = cls._provider_class(provider)
        descriptor = cls._build_descriptor(provider_class, type_override=type_override, plugin=plugin)
        with cls._lock:
            if descriptor.type in cls._items and not override:
                raise ValueError(f"Widget type '{descriptor.type}' already registered")
            cls._items[descriptor.type] = (descriptor, provider)
        Logger.debug(f"Registered widget provider: {descriptor.type}", LoggerType.APP)
        return descriptor

    @classmethod
    def register_plugin(cls, plugin_name: str, plugin_instance: Any) -> None:
        providers = getattr(plugin_instance, 'get_widget_providers', None)
        if not callable(providers):
            return
        for provider in providers() or []:
            provider_class = cls._provider_class(provider)
            if not provider_class.type:
                Logger.err(
                    f"Plugin {plugin_name}: widget provider {provider_class.__name__} has no type",
                    LoggerType.PLUGINS
                )
                continue
            prefix = f"plugin.{plugin_name}."
            widget_type = provider_class.type if provider_class.type.startswith(prefix) else prefix + provider_class.type
            cls.register(provider, type_override=widget_type, plugin=plugin_name, override=True)

    @classmethod
    def unregister_plugin(cls, plugin_name: str) -> None:
        with cls._lock:
            types = [
                widget_type
                for widget_type, (descriptor, _provider) in cls._items.items()
                if descriptor.plugin == plugin_name
            ]
            for widget_type in types:
                cls._items.pop(widget_type, None)
            if types:
                Logger.debug(f"Unregistered widget providers for plugin {plugin_name}", LoggerType.PLUGINS)

    @classmethod
    def get(cls, widget_type: str) -> tuple[WidgetDescriptor, Any] | None:
        with cls._lock:
            return cls._items.get(widget_type)

    @classmethod
    def descriptors(cls) -> list[WidgetDescriptor]:
        with cls._lock:
            return [descriptor for descriptor, _provider in cls._items.values()]


widget_registry = WidgetRegistry()

from classes.widgets.providers import register_core_providers  # noqa: E402

register_core_providers(widget_registry)
