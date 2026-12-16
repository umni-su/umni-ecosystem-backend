import hashlib
import hmac
import json
import math
import socket
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from plugins.core.umni_devices.classes.device_rest_commands import Capability, SettingCapability

# Категории, которыми прошивка помечает sensor_changed в syslog.
CATEGORY_ALIASES = {
    'ot': SettingCapability.OPENTHERM.value,
    'oc': SettingCapability.OPENCOLLECTORS.value,
}
SIGNED_CONTEXT = 'umni.syslog.v1'
SIGNED_SKEW_MS = 120_000
REPLAY_TTL_MS = SIGNED_SKEW_MS * 2


FLOAT_FORMATS = (None, 'repr', '%.15g', '%.16g', '%.17g')


def _canonical_number(value: int | float, float_format: Optional[str] = None) -> str:
    """Повторить форматирование чисел cJSON (print_number) для HMAC."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if not math.isfinite(value):
        return 'null'
    if float_format == 'repr':
        return repr(value)
    if float_format is not None:
        return float_format % value
    if value == int(value) and abs(value) <= 2_147_483_647:
        return str(int(value))
    text = '%.15g' % value
    parsed = float(text)
    max_value = max(abs(parsed), abs(value))
    if abs(parsed - value) > max_value * sys.float_info.epsilon:
        text = '%.17g' % value
    return text


def _canonical_json(value: Any, float_format: Optional[str] = None) -> str:
    if value is None:
        return 'null'
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    if isinstance(value, (int, float)):
        return _canonical_number(value, float_format)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    if isinstance(value, list):
        return '[' + ','.join(_canonical_json(v, float_format) for v in value) + ']'
    if isinstance(value, dict):
        keys = sorted(value.keys())
        return '{' + ','.join(
            json.dumps(k, ensure_ascii=False, separators=(',', ':')) + ':' + _canonical_json(value[k], float_format)
            for k in keys
        ) + '}'
    raise TypeError(f'unsupported type: {type(value)!r}')


@dataclass
class SyslogMessageData:
    timestamp: datetime
    capability: str
    identifier: str
    serial: Optional[str]
    value: Optional[str | float | int]


@dataclass
class SyslogMessage:
    """Класс для хранения полученного syslog сообщения"""
    timestamp: datetime
    source_host: str
    source_port: int
    raw_message: str
    message_type: str  # USER.INFO, USER.ERR и т.д.
    device_name: str  # umni-8389b4
    topic: str  # onewire, ntc, ai, outputs
    data: SyslogMessageData


class SyslogListener:
    """Простой syslog слушатель на UDP"""

    def __init__(self, host: str = '0.0.0.0', port: int = 514,
                 token_resolver: Optional[Callable[[str], Optional[str]]] = None):
        self.host = host
        self.port = port
        self.socket = None
        self.running = False
        self.thread = None
        self.handlers = []
        self.token_resolver = token_resolver
        self._replay: dict[str, int] = {}

    def start(self):
        """Запуск слушателя"""
        if self.running:
            Logger.debug("The Syslog listener is already running", LoggerType.PLUGINS)
            return

        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.socket.bind((self.host, self.port))
            self.running = True

            self.thread = threading.Thread(target=self._listen, daemon=True)
            self.thread.start()

            Logger.debug(f"The Syslog listener is running on {self.host}:{self.port}", LoggerType.PLUGINS)
        except Exception as e:
            Logger.err(f" Launch error: {e}", LoggerType.PLUGINS)

    def stop(self):
        """Остановка слушателя"""
        if not self.running:
            Logger.debug("The Syslog listener has already been stopped", LoggerType.PLUGINS)
            return

        self.running = False
        if self.socket:
            self.socket.close()
            self.socket = None

        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1)

        Logger.debug("Syslog listener stopped", LoggerType.PLUGINS)

    def restart(self):
        """Перезапуск слушателя"""
        Logger.debug("Restarting the syslog listener...", LoggerType.PLUGINS)
        self.stop()
        time.sleep(0.5)
        self.start()

    def add_handler(self, handler_func):
        """Добавление обработчика для сообщений"""
        self.handlers.append(handler_func)

    @staticmethod
    def _is_signed_envelope(payload: Any) -> bool:
        return isinstance(payload, dict) and 'sig' in payload and 'alg' in payload and 'v' in payload

    @staticmethod
    def _unsigned_from_raw(raw_json: str, sig_hex: str) -> Optional[str]:
        """Убрать sig из исходного канонического JSON, не переформатируя числа."""
        sig_token = '"sig":' + json.dumps(sig_hex)
        index = raw_json.find(sig_token)
        if index < 0:
            return None
        before = raw_json[:index]
        after = raw_json[index + len(sig_token):]
        if before.endswith(','):
            before = before[:-1]
        elif after.startswith(','):
            after = after[1:]
        candidate = before + after
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError):
            return None
        return candidate if isinstance(parsed, dict) else None

    def _verify_signed(self, envelope: dict[str, Any], token: str,
                       raw_json: Optional[str] = None) -> Optional[dict[str, Any]]:
        """Проверить конверт umni.syslog.v1 и вернуть вложенный data."""
        device = envelope.get('device')

        def reject(reason: str) -> None:
            Logger.debug(f"Syslog HMAC rejected ({device}): {reason}", LoggerType.PLUGINS)

        try:
            if (envelope.get('v') != 1
                    or envelope.get('alg') != 'HS256'
                    or envelope.get('ctx') != SIGNED_CONTEXT):
                reject('unsupported envelope')
                return None
            ts_raw = envelope.get('ts')
            ts = int(ts_raw) if isinstance(ts_raw, (str, int)) else None
            nonce = envelope.get('nonce')
            event = envelope.get('event')
            sig_hex = envelope.get('sig')
            if (ts is None
                    or not all(isinstance(x, str) and x for x in (nonce, device, event, sig_hex))):
                reject('missing fields')
                return None

            now_ms = int(time.time() * 1000)
            if ts + SIGNED_SKEW_MS < now_ms or ts > now_ms + SIGNED_SKEW_MS:
                reject('timestamp outside window')
                return None

            for key, seen_ts in list(self._replay.items()):
                if now_ms - seen_ts > REPLAY_TTL_MS:
                    self._replay.pop(key, None)
            replay_key = f'{device}:{nonce}'
            if replay_key in self._replay:
                reject('replay')
                return None

            unsigned = dict(envelope)
            unsigned.pop('sig', None)
            candidates = []
            if raw_json:
                # Прошивка шлёт уже канонический JSON; исходное форматирование
                # чисел (cJSON на устройстве) важнее повторной сериализации.
                raw_unsigned = self._unsigned_from_raw(raw_json, sig_hex)
                if raw_unsigned:
                    candidates.append(raw_unsigned)
            for float_format in FLOAT_FORMATS:
                candidates.append(_canonical_json(unsigned, float_format))

            for canonical in dict.fromkeys(candidates):
                expected = hmac.new(
                    token.encode('utf-8'), canonical.encode('utf-8'), hashlib.sha256
                ).hexdigest()
                if hmac.compare_digest(expected, sig_hex):
                    self._replay[replay_key] = ts
                    return envelope.get('data')

            reject('bad signature')
            return None
        except Exception as e:
            reject(str(e))
            return None

    def _parse_message(self, data: bytes, addr: tuple) -> Optional[SyslogMessage]:
        """Парсинг syslog сообщения (плоский JSON и подписанный конверт)."""
        try:
            raw = data.decode('utf-8', errors='ignore').strip()

            validated = self._validate_message(raw)
            if not validated:
                return None

            device, topic, json_str = validated
            payload = json.loads(json_str)
            if not isinstance(payload, dict):
                return None

            if self._is_signed_envelope(payload):
                envelope_device = payload.get('device')
                lookup = envelope_device if isinstance(envelope_device, str) and envelope_device else device
                token = self.token_resolver(lookup) if self.token_resolver else None
                if not token:
                    return None
                data_dict = self._verify_signed(payload, token, json_str)
                if not isinstance(data_dict, dict):
                    return None
                if isinstance(envelope_device, str) and envelope_device:
                    device = envelope_device
            else:
                # Если на устройстве задан токен, прошивка шлёт только подписанные
                # события; неподписанное считаем подделкой.
                if self.token_resolver and self.token_resolver(device):
                    return None
                data_dict = payload

            capability_raw = data_dict.get('capability')
            identifier_raw = data_dict.get('identifier')
            if not isinstance(capability_raw, str) or not isinstance(identifier_raw, str):
                return None
            capability_raw = CATEGORY_ALIASES.get(capability_raw, capability_raw)

            try:
                identifier = Capability(identifier_raw).value
            except ValueError:
                identifier = identifier_raw

            return SyslogMessage(
                timestamp=datetime.now(),
                source_host=addr[0],
                source_port=addr[1],
                raw_message=raw,
                message_type="USER.INFO",
                device_name=device,
                topic=topic,
                data=SyslogMessageData(
                    timestamp=data_dict.get('timestamp'),
                    capability=SettingCapability(capability_raw).value,
                    identifier=identifier,
                    serial=data_dict.get('serial') or None,
                    value=data_dict.get('value')
                )
            )

        except Exception:
            return None

    def _validate_message(self, raw: str) -> Optional[tuple]:
        """
        Валидация сообщения.
        Возвращает (device, topic, json_str) или None
        """
        try:
            # Убираем syslog префикс типа <14> если есть
            if raw.startswith('<') and '>' in raw:
                raw = raw.split('>', 1)[1]

            # Проверяем, что начинается с umni-
            if not raw.startswith('umni-'):
                return None

            # Разделяем на часть до JSON и сам JSON
            if ': ' not in raw:
                return None

            parts = raw.split(': ', 1)
            if len(parts) < 2:
                return None

            device_and_topic = parts[0]
            json_str = parts[1]

            # Разделяем устройство и тему
            dt_parts = device_and_topic.split(' ', 1)
            if len(dt_parts) < 2:
                return None

            device = dt_parts[0]
            topic = dt_parts[1]

            # Проверяем JSON
            json.loads(json_str)

            return device, topic, json_str

        except (json.JSONDecodeError, ValueError, IndexError):
            return None

    def _dispatch_message(self, message: SyslogMessage):
        """Отправка сообщения всем обработчикам"""
        for handler in self.handlers:
            try:
                handler(message)
            except Exception as e:
                Logger.err(f"Error in the handler: {e}", LoggerType.PLUGINS)

    def _listen(self):
        """Основной цикл прослушивания"""
        Logger.debug("We start listening to syslog messages...", LoggerType.PLUGINS)

        while self.running:
            try:
                self.socket.settimeout(0.5)
                data, addr = self.socket.recvfrom(4096)

                message = self._parse_message(data, addr)
                if message:
                    self._dispatch_message(message)

            except socket.timeout:
                continue
            except Exception as e:
                if self.running:
                    Logger.err(f"Receive error: {e}", LoggerType.PLUGINS)

    def get_status(self) -> dict:
        """Получение статуса слушателя"""
        return {
            'running': self.running,
            'host': self.host,
            'port': self.port,
            'handlers_count': len(self.handlers)
        }
