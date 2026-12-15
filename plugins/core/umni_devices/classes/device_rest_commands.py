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

import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
from typing import Optional, Dict, Any, List, Literal

import httpx
from pydantic import BaseModel, Field, AnyHttpUrl, field_validator
from enum import IntEnum, Enum


# ============ Enum Definitions ============

class AuthMode(IntEnum):
    """Режимы аутентификации WiFi"""
    OPEN = 0
    WEP = 1
    WPA_PSK = 2
    WPA2_PSK = 3
    WPA_WPA2_PSK = 4
    WPA2_ENTERPRISE = 5
    WPA3_PSK = 6
    WPA2_WPA3_PSK = 7


class IPType(IntEnum):
    """Тип получения IP адреса"""
    DHCP = 1
    STATIC = 2


class NetworkMode(IntEnum):
    """Режим сети"""
    ETH = 1
    WIFI_AP = 2


class SwitchMode(str, Enum):
    OUTPUTS = "outputs"
    OPENCOLLECTORS = "opencollectors"


class APIError(Exception):
    """Базовое исключение для ошибок API"""

    def __init__(self, message: str, status_code: Optional[int] = None, response_data: Optional[Dict] = None):
        self.message = message
        self.status_code = status_code
        self.response_data = response_data
        super().__init__(message)


class ConnectionError(APIError):
    """Ошибка соединения"""
    pass


class HTTPError(APIError):
    """HTTP ошибка"""
    pass


class ParseError(APIError):
    """Ошибка парсинга JSON"""
    pass


class PortOptionBase(BaseModel):
    index: int
    port: int


# ============ Base Response ============

class ResponseBase(BaseModel):
    """Базовый класс для всех ответов API"""
    success: bool
    status_code: Optional[int] = Field(None, description="HTTP статус код")

    class Config:
        extra = 'allow'  # Разрешаем дополнительные поля


class ConfigurationResponse(ResponseBase):
    """Ответ конфигурации"""
    data: Optional[dict[str, Any]] = None


# ============ System Info Models ============

class NetworkInfo(BaseModel):
    """Информация о сетевом подключении"""
    name: str  # ethernet | wifi | wifi_ap | ... (прошивка может добавлять новые)
    mac: str
    ip: str = Field(..., pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    mask: str = Field(..., pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    gw: str = Field(..., pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    active: bool


class HeapInfo(BaseModel):
    """Информация о куче памяти"""
    total: int
    free: int
    min: int


class Capability(str, Enum):
    """Возможности контроллера"""
    ETHERNET = 'ethernet'
    WIFI = 'wifi'
    SDCARD = 'sdcard'
    WEBSERVER = 'webserver'
    WEBHOOKS = 'webhooks'  # Добавляем
    MQTT = 'mqtt'
    OPENTHERM = 'opentherm'
    RF433 = 'rf433'
    ONEWIRE = 'onewire'
    ALARM = 'alarm'
    NTC = 'ntc'  # Добавляем общий
    NTC1 = 'ntc1'
    NTC2 = 'ntc2'
    AI = 'ai'  # Добавляем общий
    AI1 = 'ai1'
    AI2 = 'ai2'
    OPENCOLLECTORS = 'opencollectors'
    OC1 = 'oc1'
    OC2 = 'oc2'
    BUZZER = 'buzzer'
    INPUTS = 'inputs'
    INP1 = 'inp1'
    INP2 = 'inp2'
    INP3 = 'inp3'
    INP4 = 'inp4'
    INP5 = 'inp5'
    INP6 = 'inp6'
    OUTPUTS = 'outputs'
    OUT1 = 'out1'
    OUT2 = 'out2'
    OUT3 = 'out3'
    OUT4 = 'out4'
    OUT5 = 'out5'
    OUT6 = 'out6'
    OUT7 = 'out7'
    OUT8 = 'out8'


class SettingCapability(str, Enum):
    INPUTS = 'inputs'
    OUTPUTS = 'outputs'
    AI = 'ai'
    NTC = 'ntc'
    ONEWIRE = 'onewire'
    RF433 = 'rf433'
    OPENTHERM = 'opentherm'
    OPENCOLLECTORS = 'opencollectors'


class SystemInfoData(BaseModel):
    """Данные системной информации"""
    hostname: str
    title: Optional[str] = None
    fw_ver: Optional[str] = None
    device: Optional[str] = None
    # Список capabilities намеренно строками: прошивка добавляет новые (adc1, ...),
    # и строгий enum ломал бы разбор systeminfo целиком.
    capabilities: List[str]
    networks: List[NetworkInfo]
    heap: HeapInfo


class SystemInfoResponse(ResponseBase):
    """Ответ системной информации"""
    data: Optional[SystemInfoData] = None


# ============ DIO INPUTS Models ============

class DIOInput(BaseModel):
    """Цифровой вход"""
    index: int = Field(ge=1)
    port: int = Field(ge=0)
    label: str
    active: bool
    state: Literal[0, 1] = 0


class DIOInputs(BaseModel):
    """Цифровой вход"""
    inputs: List[DIOInput]
    count: int


class InputsInfoResponse(ResponseBase):
    """Данные DIO"""
    data: Optional[DIOInputs] = None


# ============ DIO OUTPUTS Models ============

class DIOOutput(BaseModel):
    """Цифровой выход"""
    index: int = Field(ge=1)
    port: int = Field(ge=0)
    label: str
    active: bool
    default_state: Literal[0, 1] = 0
    state: Literal[0, 1] = 0


class DIOOutputs(BaseModel):
    """Цифровой вход"""
    outputs: List[DIOOutput]
    count: int


class OutputsInfoResponse(ResponseBase):
    """Данные DIO"""
    data: Optional[DIOOutputs] = None


class DIOOpencollector(BaseModel):
    """Цифровой выход"""
    index: int = Field(ge=0)
    label: str
    active: bool
    state: Literal[0, 1] = 0


class DIOOpencollectors(BaseModel):
    """Цифровой вход"""
    opencollectors: List[DIOOpencollector]
    count: int


class OpencollectorsInfoResponse(ResponseBase):
    """Данные DIO"""
    data: Optional[DIOOpencollectors] = None


# ============ ADC Models ============

class ADCChannel(BaseModel):
    """ADC канал"""
    id: int = Field(ge=0)
    label: str
    active: bool


class ADCData(BaseModel):
    """Данные ADC"""
    channels: List[ADCChannel]


class ADCInfoResponse(ResponseBase):
    """Ответ ADC информации"""
    data: Optional[ADCData] = None


# ============ NTC Models ============

class NTCChannel(BaseModel):
    """NTC канал"""
    id: int = Field(ge=0)
    label: str
    active: bool


class NTCData(BaseModel):
    """Данные NTC"""
    channels: List[NTCChannel]


class NTCInfoResponse(ResponseBase):
    """Ответ NTC информации"""
    data: Optional[NTCData] = None


# ============ OneWire Models ============

class OneWireSensor(BaseModel):
    """OneWire датчик из /api/conf?section=onewire."""
    serial: str
    label: Optional[str] = None
    active: bool = True
    temperature: float = 0
    calibration: float = 0
    type: Optional[int] = None
    location: Optional[str] = None


class OneWireInfoResponse(ResponseBase):
    """Ответ OneWire информации (data — массив датчиков)."""
    data: Optional[List[OneWireSensor]] = None


# ============ RF433 Models ============

class RF433Device(BaseModel):
    """RF433 устройство"""
    mode: Optional[Literal['delete']] = None
    serial: str
    label: str
    alarm: bool
    type: int
    value: int
    triggered: bool


class RF433Data(BaseModel):
    """Данные RF433"""
    devices: List[RF433Device]


class RF433InfoResponse(ResponseBase):
    """Ответ RF433 информации"""
    data: Optional[RF433Data] = None


# ============ Opentherm Models ============

class OpenthermProperty(BaseModel):
    """Свойство OpenTherm из state.properties"""
    supported: bool = False
    read: bool = False
    write: bool = False
    value: Any = None
    min: Optional[float] = None
    max: Optional[float] = None
    unit: Optional[str] = None


class OpenthermBoilerConfig(BaseModel):
    """Конфигурация котла."""
    # Строки, а не enum: прошивка может добавить новые значения.
    control_type: str = ""
    dhw_present: bool = False
    dhw_config: str = ""
    ch2_present: bool = False
    cooling_supported: bool = False
    pump_control_allowed: bool = False
    slave_ot_version: int = 0
    slave_product_version: int = 0


class OpenthermBounds(BaseModel):
    """Границы значений"""
    min: float = 0
    max: float = 0


class OpenthermBoundsData(BaseModel):
    """Данные границ"""
    ch: OpenthermBounds = Field(default_factory=OpenthermBounds)
    dhw: OpenthermBounds = Field(default_factory=OpenthermBounds)
    hcr: Optional[OpenthermBounds] = None
    heat_curve: Optional[OpenthermBounds] = None  # старое имя в прошивках


class OpenthermSupportedFeatures(BaseModel):
    """Флаги поддерживаемых возможностей котла"""
    modulation_read: bool = False
    modulation_write: bool = False
    heat_curve_read: bool = False
    heat_curve_write: bool = False
    outside_temperature: bool = False
    return_temperature: bool = False
    pressure: bool = False
    flow_rate: bool = False
    dhw_present: bool = False
    modulating: bool = False
    ch_setpoint: bool = False
    dhw_setpoint: bool = False
    boiler_temperature: bool = False
    dhw_temperature: bool = False
    flame: bool = False
    fault: bool = False
    ch2_present: bool = False
    cooling_supported: bool = False
    pump_control_allowed: bool = False


class OpenthermFaults(BaseModel):
    """Детали ошибки котла (присутствуют только при is_fault)"""
    active: bool = False
    diagnostic: bool = False
    service_request: bool = False
    can_reset: bool = False
    low_water_pressure: bool = False
    gas_flame_fault: bool = False
    air_pressure_fault: bool = False
    water_over_temp: bool = False
    oem_fault_code: int = 0
    oem_diagnostic_code: int = 0


class OpenthermState(BaseModel):
    """Состояние OpenTherm (ключи соответствуют JSON прошивки)"""
    en: bool = False
    ready: bool = False
    adapter_success: bool = False
    status_code: int = 0

    ch_en: bool = False
    ch_sp: float = 0
    dhw_en: bool = False
    dhw_sp: float = 0
    otc_en: bool = False
    cool_en: bool = False
    ch2_en: bool = False
    mod: float = 0
    hcr: float = 0

    ch_active: bool = False
    dhw_active: bool = False
    flame_on: bool = False
    is_fault: bool = False
    diagnostic: bool = False
    reset_available: bool = False
    reset_pending: bool = False
    reset_result: str = ""

    boiler_temperature: float = 0
    return_temperature: float = 0
    dhw_temperature: float = 0
    outside_temperature: float = 0
    modulation: float = 0
    pressure: float = 0
    flow_rate: float = 0
    flow_rate_ch2: float = 0
    fault_code: int = 0

    boiler_config: OpenthermBoilerConfig = Field(default_factory=OpenthermBoilerConfig)
    bounds: OpenthermBoundsData = Field(default_factory=OpenthermBoundsData)
    supported_features: OpenthermSupportedFeatures = Field(default_factory=OpenthermSupportedFeatures)
    properties: Dict[str, OpenthermProperty] = Field(default_factory=dict)
    faults: Optional[OpenthermFaults] = None


class OpenthermData(BaseModel):
    """Данные Opentherm"""
    state: OpenthermState


class OpenthermInfoResponse(ResponseBase):
    """Ответ Opentherm информации"""
    data: Optional[OpenthermData] = None


class OpenthermResetData(BaseModel):
    """Результат сброса ошибки котла"""
    reset_sent: bool = False
    pending: bool = False
    reason: str = ""


class OpenthermResetResponse(ResponseBase):
    """Ответ сброса ошибки котла"""
    data: Optional[OpenthermResetData] = None


# ============ Switch Models ============

class SwitchRequest(BaseModel):
    """Запрос на переключение выхода"""
    mode: SwitchMode
    index: int = Field(ge=1)
    level: bool


class SwitchData(BaseModel):
    """Данные ответа переключения"""
    mode: str
    index: int
    level: bool
    status: str


class SwitchResponse(ResponseBase):
    """Ответ на переключение"""
    data: Optional[SwitchData] = None


# ============ Settings Models ============

class MQTTSettings(BaseModel):
    """Настройки MQTT"""
    en: bool
    host: str
    port: int = Field(ge=0, le=65535)
    user: Optional[str] = None
    password: Optional[str] = None


class WebhookSettings(BaseModel):
    """Настройки Webhook"""
    en: bool
    url: AnyHttpUrl


class OutputSettings(BaseModel):
    """Настройки выхода"""
    en: bool
    label: Optional[str] = None
    index: int
    default_state: Optional[Literal[0, 1]] = None


class InputSettings(BaseModel):
    """Настройки входа"""
    en: bool
    label: Optional[str] = None
    index: int


class NTCSettings(BaseModel):
    """Настройки NTC"""
    channel: int = Field(ge=0)
    active: bool
    offset: float = 0.0
    label: str


class ADCSettings(BaseModel):
    """Настройки ADC"""
    channel: int = Field(ge=0)
    active: bool
    offset: float = 0.0
    label: str


class OneWireSettings(BaseModel):
    """Настройки OneWire"""
    serial: str = Field(..., min_length=16, max_length=16)
    label: str
    active: bool
    calibration: float = 0.0


class RF433Settings(BaseModel):
    """Настройки RF433"""
    mode: Optional[Literal['delete']] = None
    serial: int
    label: str
    alaram: bool
    type: int


class OpenthermSettings(BaseModel):
    """Настройки Opentherm"""
    en: bool
    ch_en: bool
    ch_sp: int
    dhw_en: bool
    dhw_sp: int
    ch2_en: bool
    cool_en: bool
    mod: int = Field(ge=0, le=100)
    otc_en: bool


class SettingsRequest(BaseModel):
    """Запрос на обновление настроек"""
    setting: Literal['mqtt', 'webhook', 'outputs', 'inputs', 'ntc', 'adc', 'onewire', 'rf433', 'opentherm']
    values: Dict[str, Any]


class SettingsData(BaseModel):
    """Данные ответа настроек"""
    setting: str
    values: Dict[str, Any]
    status: str


class SettingsResponse(ResponseBase):
    """Ответ на обновление настроек"""
    data: Optional[SettingsData] = None


# ============ Configuration Models ============

class WiFiAPSettings(BaseModel):
    """Настройки WiFi AP"""
    wifi_ap_ssid: Optional[str] = None
    wifi_ap_password: Optional[str] = None
    wifi_ap_channel: Optional[int] = Field(None, ge=1, le=13)
    wifi_ap_max_connections: Optional[int] = Field(None, ge=1, le=10)
    wifi_ap_hidden: Optional[bool] = None


class WiFiSTASettings(BaseModel):
    """Настройки WiFi STA"""
    wifi_sta_ssid: Optional[str] = None
    wifi_sta_password: Optional[str] = None
    wifi_sta_ip_type: Optional[IPType] = None
    wifi_sta_ip: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    wifi_sta_netmask: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    wifi_sta_gateway: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    wifi_sta_dns: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')


class EthernetSettings(BaseModel):
    """Настройки Ethernet"""
    eth_ip_type: Optional[IPType] = None
    eth_ip: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    eth_netmask: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    eth_gateway: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
    eth_dns: Optional[str] = Field(None, pattern=r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')


class SystemSettings(BaseModel):
    """Системные настройки"""
    title: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    ntp: Optional[str] = None
    timezone: Optional[str] = None
    socket_port: Optional[int] = Field(None, ge=1, le=65535)
    token: Optional[str] = None
    network_mode: Optional[NetworkMode] = None


class ConfigurationData(BaseModel):
    """Данные конфигурации"""
    title: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    ntp: Optional[str] = None
    timezone: Optional[str] = None
    socket_port: Optional[int] = None
    token: Optional[str] = None
    network_mode: Optional[int] = None
    wifi_sta_ssid: Optional[str] = None
    wifi_sta_password: Optional[str] = None
    wifi_sta_ip_type: Optional[int] = None
    wifi_sta_ip: Optional[str] = None
    wifi_sta_netmask: Optional[str] = None
    wifi_sta_gateway: Optional[str] = None
    wifi_sta_dns: Optional[str] = None
    wifi_ap_ssid: Optional[str] = None
    wifi_ap_password: Optional[str] = None
    eth_ip_type: Optional[int] = None
    eth_ip: Optional[str] = None
    eth_netmask: Optional[str] = None
    eth_gateway: Optional[str] = None
    eth_dns: Optional[str] = None


# ============ WiFi Scan Models ============

class WiFiNetwork(BaseModel):
    """WiFi сеть"""
    ssid: str
    rssi: int
    channel: int = Field(ge=1, le=13)
    authmode: int
    authmode_name: str


class WiFiScanResponse(ResponseBase):
    """Ответ сканирования WiFi"""
    data: Optional[List[WiFiNetwork]] = None


# ============ Beep Models ============

class BeepRequest(BaseModel):
    """Запрос на звуковой сигнал"""
    count: int = Field(ge=1)
    on_ms: int = Field(ge=0, le=1000)
    off_ms: int = Field(ge=0, le=1000)

    @field_validator('count')
    @classmethod
    def validate_count(cls, v):
        if v < 1:
            raise ValueError('count must be >= 1')
        return v


class BeepData(BaseModel):
    """Данные ответа звукового сигнала"""
    count: int
    on_ms: int
    off_ms: int
    status: str


class BeepResponse(ResponseBase):
    """Ответ на звуковой сигнал"""
    data: Optional[BeepData] = None


# ============ State Models ============

class StateValue(BaseModel):
    """Значение состояния"""
    value: float


class StateHistory(BaseModel):
    """История состояния"""
    name: str
    timestamps: List[int]
    values: List[float]
    count: int


class StateData(BaseModel):
    """Данные состояния"""
    state: StateValue
    history: StateHistory


class StateResponse(ResponseBase):
    """Ответ состояния"""
    data: Optional[StateData] = None


# ============ Automation Models ============

class Condition(BaseModel):
    """Условие автоматизации"""
    capability: str
    op: Literal['>', '<', '>=', '<=', '==', '!=']
    value: float
    subtype: Optional[str] = None


class Action(BaseModel):
    """Действие автоматизации"""
    capability: str
    action: Any
    subtype: Optional[str] = None


class Automation(BaseModel):
    """Автоматизация"""
    id: int
    if_: Condition = Field(alias='if')
    then: List[Action]
    else_: Optional[List[Action]] = Field(None, alias='else')

    class Config:
        populate_by_name = True


class AutomationData(BaseModel):
    """Данные автоматизаций"""
    automations: List[Automation]


class AutomationResponse(ResponseBase):
    """Ответ списка автоматизаций"""
    data: Optional[List[Automation]] = None


class AutomationCreateRequest(BaseModel):
    """Запрос на создание автоматизации"""
    if_: Condition = Field(alias='if')
    then: List[Action]
    else_: Optional[List[Action]] = Field(None, alias='else')

    class Config:
        populate_by_name = True


class AutomationCreateResponse(ResponseBase):
    """Ответ создания автоматизации"""
    data: Optional[Automation] = None


class AutomationUpdateResponse(ResponseBase):
    """Ответ обновления автоматизации"""
    data: Optional[Automation] = None


class AutomationDeleteResponse(ResponseBase):
    """Ответ удаления автоматизации"""
    data: Optional[Dict[str, Any]] = None


# ============ Main Client Class ============

class DeviceRestCommands:
    def __init__(self, ip_address: str, timeout: int = 10, protocol: str = 'http', token: Optional[str] = None,
                 allow_bearer_fallback: bool = False):
        """
        Инициализация клиента

        :param ip_address: IP адрес контроллера
        :param timeout: Таймаут запроса в секундах
        :param protocol: Протокол (http или https)
        :param token: Админский токен контроллера (webserver token). Если задан, запросы подписываются HMAC
        :param allow_bearer_fallback: При 401 на HMAC повторить запрос с Bearer (токен уходит открытым текстом)
        """
        self.ip = ip_address
        self.protocol = protocol
        self.timeout = timeout
        self.token = token
        self.allow_bearer_fallback = allow_bearer_fallback
        self.last_auth_mode: Optional[str] = None  # hmac | bearer, режим последнего успешного запроса
        # Допускаем передачу как "192.168.1.10", так и "http://192.168.1.10"
        self.host = ip_address
        if '://' in ip_address:
            parsed = urllib.parse.urlsplit(ip_address)
            self.protocol = parsed.scheme or protocol
            self.host = parsed.netloc
        self.base_url = f"{self.protocol}://{self.host}"

    def _hmac_headers(self, method: str, uri: str, body: bytes) -> Dict[str, str]:
        """Заголовки admin-HMAC (um_trust). uri включает query-строку, как в req->uri прошивки."""
        ts = str(int(time.time() * 1000))
        nonce = secrets.token_hex(16)
        body_hash = hashlib.sha256(body).hexdigest()
        canonical = f"UMNI1\n{method}\n{uri}\n{ts}\n{nonce}\n{body_hash}"
        sig = hmac.new(self.token.encode('utf-8'), canonical.encode('utf-8'), hashlib.sha256).hexdigest()
        return {
            'X-UMNI-Device': 'admin',
            'X-UMNI-Timestamp': ts,
            'X-UMNI-Nonce': nonce,
            'X-UMNI-Signature': sig,
        }

    def _request(self, method: str, endpoint: str, data: Optional[Dict] = None,
                 params: Optional[Dict] = None) -> Dict[str, Any]:
        """
        Внутренний метод для выполнения запросов
        :return: Ответ от API в виде словаря
        :raises: APIError, ConnectionError, HTTPError, ParseError
        """
        uri = endpoint
        if params:
            uri += "?" + urllib.parse.urlencode(params)

        body = b''
        if data is not None:
            body = json.dumps(data, default=lambda x: x.value if isinstance(x, Enum) else x).encode('utf-8')

        if self.token:
            modes = ['hmac', 'bearer'] if self.allow_bearer_fallback else ['hmac']
        else:
            modes = [None]

        for index, mode in enumerate(modes):
            headers = {'Content-Type': 'application/json'}
            if mode == 'hmac':
                headers.update(self._hmac_headers(method, uri, body))
            elif mode == 'bearer':
                headers['Authorization'] = f'Bearer {self.token}'
            try:
                response = self._send(method, f"{self.base_url}{uri}", body if data is not None else None, headers)
                self.last_auth_mode = mode
                return response
            except HTTPError as e:
                if e.status_code == 401 and index < len(modes) - 1:
                    continue
                raise
        raise HTTPError(message='No auth mode succeeded', status_code=401)

    def _send(self, method: str, url: str, body: Optional[bytes], headers: Dict[str, str]) -> Dict[str, Any]:
        # httpx, в отличие от прошлого urllib-клиента, корректно обрабатывает кириллицу (IDN),
        # поэтому устройства с hostname вида "umni-XXXX.local" тоже доступны.
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.request(method, url, content=body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.TimeoutException) as e:
            raise ConnectionError(
                message=f"Connection error with {self.host}: {e}",
                status_code=None
            )
        except httpx.HTTPError as e:
            raise APIError(
                message=f"Request error with {self.host}: {e}",
                status_code=None
            )

        if response.status_code >= 400:
            try:
                error_json = response.json()
            except (json.JSONDecodeError, ValueError):
                raise HTTPError(
                    message=f"HTTP {response.status_code}: {response.reason_phrase}",
                    status_code=response.status_code
                )
            message = error_json.get('error') or error_json.get('detail') or f"HTTP {response.status_code}"
            raise HTTPError(
                message=message,
                status_code=response.status_code,
                response_data=error_json if isinstance(error_json, dict) else None
            )

        try:
            result = response.json()
        except (json.JSONDecodeError, ValueError) as e:
            raise ParseError(
                message=f"Invalid JSON response: {e}",
                status_code=response.status_code
            )
        result['status_code'] = response.status_code
        return result

    # ============ GET Methods ============

    def get_system_info(self) -> SystemInfoResponse:
        """Получение системной информации"""
        return SystemInfoResponse(**self._request('GET', '/api/systeminfo'))

    def get_inputs_info(self) -> InputsInfoResponse:
        """Получение информации о цифровых входах/выходах"""
        response = self.get_configuration(section=SettingCapability.INPUTS.value)
        return InputsInfoResponse.model_validate(response.model_dump())

    def get_outputs_info(self) -> OutputsInfoResponse:
        """Получение информации о цифровых входах/выходах"""
        response = self.get_configuration(section=SettingCapability.OUTPUTS.value)
        return OutputsInfoResponse.model_validate(response.model_dump())

    def get_opencollectors_info(self) -> OpencollectorsInfoResponse:
        """Получение информации о цифровых входах/выходах"""
        response = self.get_configuration(section=SettingCapability.OPENCOLLECTORS.value)
        return OpencollectorsInfoResponse.model_validate(response.model_dump())

    def get_adc_info(self) -> ADCInfoResponse:
        """Получение информации об аналоговых входах"""
        response = self.get_configuration(section=SettingCapability.AI.value)
        return ADCInfoResponse.model_validate(response.model_dump())

    def get_ntc_info(self) -> NTCInfoResponse:
        """Получение информации о NTC датчиках"""
        response = self.get_configuration(section=SettingCapability.NTC.value)
        return NTCInfoResponse.model_validate(response.model_dump())

    def get_onewire_info(self) -> OneWireInfoResponse:
        """Получение информации о OneWire датчиках (ответ — массив)."""
        return OneWireInfoResponse(**self._request(
            'GET', '/api/conf', params={'section': SettingCapability.ONEWIRE.value}
        ))

    def get_rf433_info(self) -> RF433InfoResponse:
        """Получение информации об RF433 устройствах"""
        response = self.get_configuration(section=SettingCapability.RF433.value)
        return RF433InfoResponse.model_validate(response.model_dump())

    def get_configuration(self, section: str) -> ConfigurationResponse:
        """
        Получение конфигурации устройства или секции

        :param section: Секция конфигурации
        """
        params = {}
        if section:
            params['section'] = section
        return ConfigurationResponse(**self._request('GET', '/api/conf', params=params))

    def get_automations(self) -> AutomationResponse:
        """Получение списка автоматизаций"""
        return AutomationResponse(**self._request('GET', '/api/automations'))

    def get_state(self, capability: str) -> StateResponse:
        """
        Получение состояния сенсора

        :param capability: Имя capability (ntc1, ntc2, ai1, ai2, opentherm)
        """
        data = {"capability": capability}
        return StateResponse(**self._request('POST', '/api/state', data=data))

    def get_opentherm_info(self) -> OpenthermInfoResponse:
        """Получение состояния и свойств OpenTherm"""
        return OpenthermInfoResponse(**self._request(
            'POST', '/api/state', data={"capability": Capability.OPENTHERM.value}
        ))

    def reset_opentherm_fault(self) -> OpenthermResetResponse:
        """Сброс ошибки котла (remote reset). Прошивка требует непустой JSON."""
        return OpenthermResetResponse(**self._request('POST', '/api/opentherm/reset', data={}))

    # ============ POST Methods ============

    def update_settings(self, setting: Literal[
        'mqtt', 'webhook', 'outputs', 'inputs', 'ntc', 'adc', 'onewire', 'rf433', 'opentherm'],
                        values: Dict[str, Any]) -> SettingsResponse:
        """
        Обновление настроек контроллера
        """
        data = {"setting": setting, "values": values}
        return SettingsResponse(**self._request('POST', '/api/settings', data=data))

    def switch_output(self, index: int, level: bool) -> SwitchResponse:
        """Переключение цифрового выхода"""
        data = {"mode": SwitchMode.OUTPUTS, "index": index, "level": level}
        return SwitchResponse(**self._request('POST', '/api/switch', data=data))

    def switch_opencollectors(self, index: int, level: bool) -> SwitchResponse:
        """Переключение выхода открытого коллектора"""
        data = {"mode": SwitchMode.OPENCOLLECTORS, "index": index, "level": level}
        return SwitchResponse(**self._request('POST', '/api/switch', data=data))

    def scan_wifi(self) -> WiFiScanResponse:
        """Сканирование доступных WiFi сетей"""
        return WiFiScanResponse(**self._request('POST', '/api/wifi/scan'))

    def beep(self, count: int = 1, on_ms: int = 200, off_ms: int = 200) -> BeepResponse:
        """Включение пищалки"""
        data = {"count": max(1, count), "on_ms": min(1000, max(0, on_ms)), "off_ms": min(1000, max(0, off_ms))}
        return BeepResponse(**self._request('POST', '/api/beep', data=data))

    def save_full_configuration(self, config: Dict[str, Any]) -> ConfigurationResponse:
        """Сохранение полной конфигурации устройства"""
        return ConfigurationResponse(**self._request('POST', '/api/configuration', data=config))

    def create_automation(self, if_condition: Dict[str, Any], then_actions: List[Dict[str, Any]],
                          else_actions: Optional[List[Dict[str, Any]]] = None) -> AutomationCreateResponse:
        """Создание автоматизации"""
        data = {"if": if_condition, "then": then_actions}
        if else_actions:
            data["else"] = else_actions
        return AutomationCreateResponse(**self._request('POST', '/api/automations', data=data))

    # ============ PUT Methods ============

    def update_automation(self, automation_id: int, if_condition: Dict[str, Any],
                          then_actions: List[Dict[str, Any]],
                          else_actions: Optional[List[Dict[str, Any]]] = None) -> AutomationUpdateResponse:
        """Обновление автоматизации"""
        data = {"if": if_condition, "then": then_actions}
        if else_actions:
            data["else"] = else_actions
        return AutomationUpdateResponse(**self._request('PUT', f'/api/automations/{automation_id}', data=data))

    # ============ DELETE Methods ============

    def delete_automation(self, automation_id: int) -> AutomationDeleteResponse:
        """Удаление автоматизации"""
        return AutomationDeleteResponse(**self._request('DELETE', f'/api/automations/{automation_id}'))

    # ============ Convenience Methods ============

    def configure_mqtt(self, enabled: bool, host: str, port: int,
                       username: Optional[str] = None, password: Optional[str] = None) -> SettingsResponse:
        """Настройка MQTT"""
        values = {"en": enabled, "host": host, "port": port}
        if username is not None:
            values["user"] = username
        if password is not None:
            values["password"] = password
        return self.update_settings('mqtt', values)

    def configure_webhook(self, enabled: bool, url: str) -> SettingsResponse:
        """Настройка Webhook"""
        values = {"en": enabled, "url": url}
        return self.update_settings('webhook', values)

    def configure_ntc(self, channel: int, active: bool, label: str, offset: float = 0.0) -> SettingsResponse:
        """Настройка NTC датчика"""
        values = {"channel": channel, "active": active, "offset": offset, "label": label}
        return self.update_settings('ntc', values)

    def configure_adc(self, channel: int, active: bool, label: str, offset: float = 0.0) -> SettingsResponse:
        """Настройка ADC канала"""
        values = {"channel": channel, "active": active, "offset": offset, "label": label}
        return self.update_settings('adc', values)

    def configure_onewire(self, serial: str, label: str, active: bool, calibration: float = 0.0) -> SettingsResponse:
        """Настройка OneWire датчика"""
        values = {"serial": serial, "label": label, "active": active, "calibration": calibration}
        return self.update_settings('onewire', values)

    def configure_rf433(self, serial: int, label: str, alarm: bool,
                        device_type: int, mode: Optional[str] = None) -> SettingsResponse:
        """Настройка RF433 устройства"""
        values = {"serial": serial, "label": label, "alaram": alarm, "type": device_type}
        if mode:
            values["mode"] = mode
        return self.update_settings('rf433', values)

    def configure_opentherm(self, **kwargs) -> SettingsResponse:
        """Настройка OPENTHERM"""
        allowed_params = {'en', 'ch_en', 'ch_sp', 'dhw_en', 'dhw_sp', 'ch2_en', 'cool_en', 'mod', 'otc_en'}
        values = {k: v for k, v in kwargs.items() if k in allowed_params}
        return self.update_settings('opentherm', values)

    def configure_dio_output(self, index: int, enabled: bool, label: Optional[str] = None,
                             default_state: int = 0) -> SettingsResponse:
        """Настройка цифрового выхода"""
        values = {"en": enabled, "index": index, "default_state": default_state}
        if label:
            values["label"] = label
        return self.update_settings('outputs', values)

    def configure_dio_input(self, index: int, enabled: bool, label: Optional[str] = None) -> SettingsResponse:
        """Настройка цифрового входа"""
        values = {"en": enabled, "index": index}
        if label:
            values["label"] = label
        return self.update_settings('inputs', values)

    def check_connection(self) -> bool:
        """Проверка соединения с контроллером"""
        try:
            result = self.get_system_info()
            return result.success
        except Exception:
            return False
