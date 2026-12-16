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

import types
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar, Type, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from classes.l10n.l10n import _


class WidgetOptions(BaseModel):
    """Базовые настройки экземпляра виджета дашборда."""
    model_config = ConfigDict(extra='ignore')


class WidgetUnavailableError(Exception):
    """Провайдер не может отдать данные (нет сущности, выключен плагин и т.п.)."""


@dataclass
class WidgetContext:
    user: Any = None
    permissions: set[str] = field(default_factory=set)


@dataclass
class WidgetDescriptor:
    type: str
    title: str
    description: str
    category: str
    render: str
    options_model: Type[BaseModel]
    icon: str = 'mdi-widgets-outline'
    refresh_ms: int = 5000
    cache_ttl_ms: int = 0
    default_w: int = 4
    default_h: int = 3
    min_w: int = 2
    min_h: int = 2
    permissions: tuple[str, ...] = ()
    plugin: str | None = None


class WidgetProvider:
    """Базовый провайдер виджета.

    Наследники описывают метаданные и реализуют fetch(options, ctx).
    """
    type: ClassVar[str] = ''
    title: ClassVar[str] = ''
    description: ClassVar[str] = ''
    category: ClassVar[str] = 'general'
    render: ClassVar[str] = 'table'
    icon: ClassVar[str] = 'mdi-widgets-outline'
    options_model: ClassVar[Type[BaseModel]] = WidgetOptions
    refresh_ms: ClassVar[int] = 5000
    cache_ttl_ms: ClassVar[int] = 0
    default_w: ClassVar[int] = 4
    default_h: ClassVar[int] = 3
    min_w: ClassVar[int] = 2
    min_h: ClassVar[int] = 2
    permissions: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def fetch(cls, options: BaseModel, ctx: WidgetContext) -> Any:
        raise NotImplementedError


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0], True
    return annotation, False


def _prop_constraints(prop: dict) -> dict:
    result = {}
    candidates = [prop]
    for item in prop.get('anyOf') or []:
        if isinstance(item, dict):
            candidates.append(item)
    for candidate in candidates:
        for src, dst in (('minimum', 'min'), ('maximum', 'max'),
                         ('minLength', 'minLength'), ('maxLength', 'maxLength')):
            if src in candidate and dst not in result:
                result[dst] = candidate[src]
    return result


def _field_type(field: FieldInfo) -> tuple[str, list[dict] | None, Any]:
    base, _optional = _unwrap_optional(field.annotation)
    if isinstance(base, type) and issubclass(base, Enum):
        labels = getattr(base, 'labels', {}) or {}
        options = [
            {
                'value': member.value,
                'label': _(labels.get(member.value, str(member.value).replace('_', ' ').title())),
            }
            for member in base
        ]
        return 'string', options, base
    if base is bool:
        return 'boolean', None, base
    if base is int:
        return 'integer', None, base
    if base is float:
        return 'number', None, base
    if base is str:
        return 'string', None, base
    return 'string', None, base


def build_options_schema(model_cls: Type[BaseModel]) -> dict:
    raw_schema = model_cls.model_json_schema()
    properties = raw_schema.get('properties', {})
    fields = {}
    for name, field_info in model_cls.model_fields.items():
        field_type, enum_options, _base = _field_type(field_info)
        extra = field_info.json_schema_extra or {}
        prop = properties.get(name, {})
        constraints = _prop_constraints(prop)
        if enum_options:
            constraints['options'] = enum_options
        ui_type = extra.get('ui_type')
        if not ui_type:
            if enum_options or extra.get('source'):
                ui_type = 'select'
            else:
                ui_type = {
                    'string': 'text',
                    'integer': 'number',
                    'number': 'number',
                    'boolean': 'checkbox',
                }.get(field_type, 'text')
        required = field_info.is_required()
        default = None if required else field_info.get_default(call_default_factory=True)
        if default is PydanticUndefined:
            default = None
        if isinstance(default, Enum):
            default = default.value
        item = {
            'type': field_type,
            'ui_type': ui_type,
            'label': _(field_info.title or name.replace('_', ' ').capitalize()),
            'description': _(field_info.description or ''),
            'required': required,
            'constraints': constraints,
            'default': default,
        }
        if extra.get('source'):
            item['source'] = extra['source']
        if extra.get('clearable'):
            item['clearable'] = True
        fields[name] = item
    return {'fields': fields}
