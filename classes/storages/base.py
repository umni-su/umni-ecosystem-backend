#  Copyright (C) 2026 Mikhail Sazanov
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

from abc import ABC, abstractmethod
from typing import Any, Dict, Type, ClassVar

from classes.crypto.crypto import Crypto
from classes.l10n.l10n import _
from classes.ui.ui_form_generator import UIEnhancedModel


class StorageOptionsBaseModel(UIEnhancedModel):
    """Базовая модель настроек хранилища (секреты шифруются как в уведомлениях)."""
    model_description: ClassVar[str] = ''

    def model_post_init(self, __context):
        for field_name, field_info in self.__class__.model_fields.items():
            extra = field_info.json_schema_extra or {}
            if extra.get('sensitive'):
                value = getattr(self, field_name, None)
                if isinstance(value, str) and value and not value.startswith('gAAAAA'):
                    setattr(self, field_name, Crypto.encrypt(value))

    def get_decrypted(self, field_name: str):
        value = getattr(self, field_name, None)
        if isinstance(value, str) and value.startswith('gAAAAA'):
            try:
                return Crypto.decrypt(value)
            except Exception:
                return value
        return value

    @classmethod
    def get_options_schema(cls) -> Dict[str, Any]:
        """UI-схема настроек без создания экземпляра модели."""
        raw_schema = cls.model_json_schema()
        ui_schema = {
            "model_name": cls.__name__,
            "model_description": _(getattr(cls, 'model_description', '')),
            "fields": {},
        }
        for field_name, field_info in cls.model_fields.items():
            field_schema = raw_schema.get("properties", {}).get(field_name, {})
            extra = field_info.json_schema_extra or {}
            sensitive = extra.get('sensitive', False)
            ui_schema["fields"][field_name] = {
                "type": UIEnhancedModel._get_type_from_json_schema_only(field_schema),
                "required": field_name in raw_schema.get("required", []),
                "ui_type": UIEnhancedModel._get_ui_type_with_enum(field_schema, field_info, sensitive),
                "label": _(field_info.title or field_name),
                "description": _(field_info.description or ""),
                "constraints": UIEnhancedModel._get_field_constraints_with_enum(field_schema, field_info),
                "is_sensitive": sensitive,
                "sensitive_type": extra.get('sensitive_type', 'encrypted') if sensitive else None,
            }
        return ui_schema


class BaseStorageDriver(ABC):
    """Универсальный драйвер хранилища."""
    type: str = ''
    name: str = ''
    description: str = ''
    # Роли хранилища: stream — запись камер, backup — архивация готовых файлов.
    capabilities: set[str] = set()
    options_model: Type[StorageOptionsBaseModel] = StorageOptionsBaseModel

    def __init__(self, options: StorageOptionsBaseModel):
        self.options = options

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities

    @abstractmethod
    def check(self) -> tuple[bool, str | None]:
        """Проверка доступности. Возвращает (ok, текст ошибки)."""

    def usage(self) -> Dict[str, Any] | None:
        """Занятость носителя: total/used/free/percent/used_total."""
        return None

    def local_path(self) -> str:
        """Локальный путь в ФС; есть только у stream-хранилищ."""
        raise NotImplementedError

    @abstractmethod
    def exists(self, rel_path: str) -> bool:
        ...

    @abstractmethod
    def read_bytes(self, rel_path: str) -> bytes | None:
        ...

    @abstractmethod
    def write_bytes(self, rel_path: str, data: bytes) -> bool:
        ...

    @abstractmethod
    def delete(self, rel_path: str) -> bool:
        ...

    def write_stream(self, rel_path: str, chunks) -> bool:
        """Потоковая запись большого объекта без буферизации целиком в памяти."""
        raise NotImplementedError

    def read_stream(self, rel_path: str, offset: int = 0, length: int | None = None):
        """Потоковое чтение объекта (итератор байтов) с необязательным диапазоном."""
        raise NotImplementedError

    def read_range(self, rel_path: str, offset: int, length: int) -> bytes | None:
        data = self.read_stream(rel_path, offset=offset, length=length)
        if data is None:
            return None
        out = bytearray()
        for chunk in data:
            out.extend(chunk)
            if len(out) >= length:
                return bytes(out[:length])
        return bytes(out)

    def stat_size(self, rel_path: str) -> int | None:
        return None

    def cleanup_incomplete(self) -> int:
        """Удаляет незавершённые загрузки/временные файлы бэкапов. Возвращает количество."""
        return 0
