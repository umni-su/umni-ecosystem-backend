# Copyright (C) 2026 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Any, Optional

from config.dependencies import get_ecosystem
from plugins.core.umni_devices.classes.device_rest_commands import DeviceRestCommands, HTTPError

META_KEY = 'umni'
TOKEN_FIELD = 'api_token'

AUTH_OK = 'ok'  # Токен привязан и принят устройством
AUTH_NONE = 'none'  # Устройство открыто (токен на нём не задан)
AUTH_REQUIRED = 'required'  # Устройство защищено, токен не привязан или неверный
AUTH_OFFLINE = 'offline'  # Устройство не отвечает


def umni_meta(meta: Optional[dict]) -> dict:
    return (meta or {}).get(META_KEY) or {}


def get_token(meta: Optional[dict]) -> Optional[str]:
    """Токен из meta устройства (расшифрованный). None, если не привязан."""
    encrypted = umni_meta(meta).get(TOKEN_FIELD)
    if not encrypted:
        return None
    return get_ecosystem().crypto.decrypt(encrypted)


def encrypt_token(token: str) -> str:
    return get_ecosystem().crypto.encrypt(token)


def make_client(
        ip: str,
        token: Optional[str] = None,
        protocol: str = 'http',
        timeout: int = 10,
        allow_bearer_fallback: bool = False,
) -> DeviceRestCommands:
    return DeviceRestCommands(
        ip_address=ip,
        timeout=timeout,
        protocol=protocol,
        token=token,
        allow_bearer_fallback=allow_bearer_fallback,
    )


def probe(ip: str, token: Optional[str] = None, timeout: int = 3) -> str:
    """Проверка доступности устройства по systeminfo без привязки к плагину."""
    try:
        res = make_client(ip, token=token, timeout=timeout).get_system_info()
        if not res.success:
            return AUTH_OFFLINE
        return AUTH_OK if token else AUTH_NONE
    except HTTPError as e:
        return AUTH_REQUIRED if e.status_code == 401 else AUTH_OFFLINE
    except Exception:
        return AUTH_OFFLINE


def update_umni_meta(meta: Optional[dict], **fields: Any) -> dict:
    """Копия meta с обновлёнными полями блока umni. Остальные ключи не трогаем."""
    result = dict(meta or {})
    umni = dict(result.get(META_KEY) or {})
    umni.update({k: v for k, v in fields.items() if v is not None})
    result[META_KEY] = umni
    return result
