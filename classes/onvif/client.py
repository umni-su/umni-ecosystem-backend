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

"""Минимальный ONVIF-клиент (SOAP 1.2 + WS-Security UsernameToken).

Реализует только то, что нужно проекту: информацию об устройстве,
медиа-профили/RTSP-ссылки и PTZ (повороты/зум/пресеты).
Без внешних зависимостей: requests + стандартный xml.etree.
"""

import base64
import hashlib
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import requests
from requests.auth import HTTPDigestAuth

SOAP_NS = 'http://www.w3.org/2003/05/soap-envelope'
DEVICE_NS = 'http://www.onvif.org/ver10/device/wsdl'
MEDIA_NS = 'http://www.onvif.org/ver10/media/wsdl'
PTZ10_NS = 'http://www.onvif.org/ver10/ptz/wsdl'
PTZ20_NS = 'http://www.onvif.org/ver20/ptz/wsdl'
IMAGING10_NS = 'http://www.onvif.org/ver10/imaging/wsdl'
IMAGING20_NS = 'http://www.onvif.org/ver20/imaging/wsdl'
SCHEMA_NS = 'http://www.onvif.org/ver10/schema'
WSSE_NS = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd'
WSU_NS = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd'
PASSWORD_DIGEST_TYPE = (
    'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest'
)
NONCE_ENCODING_TYPE = (
    'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary'
)

# Смещение часов устройства кэшируется по адресу: Created в WS-Security
# должен быть близок к часам камеры, а GetSystemDateAndTime — лишний запрос.
_TIME_OFFSET_TTL = 300.0
_time_offsets: dict[tuple[str, int], tuple[float, timedelta]] = {}
_time_offsets_lock = threading.Lock()


class OnvifError(Exception):
    """Ошибка ONVIF-запроса (сеть, авторизация, SOAP Fault)."""


class OnvifUnsupportedError(OnvifError):
    """Камера не поддерживает запрошенную возможность (например, PTZ)."""


@dataclass(frozen=True)
class PtzTarget:
    xaddr: str
    namespace: str
    profile_token: str
    zoom_supported: bool = True


# Элементы PTZConfiguration, по которым камера заявляет поддержку зума
_ZOOM_CONFIG_TAGS = {
    'ZoomLimits',
    'DefaultAbsoluteZoomPositionSpace',
    'DefaultRelativeZoomTranslationSpace',
    'DefaultContinuousZoomVelocitySpace',
}


def _local(tag: str) -> str:
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _child(elem: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if elem is None:
        return None
    for c in elem:
        if _local(c.tag) == name:
            return c
    return None


def _path(elem: Optional[ET.Element], *names: str) -> Optional[ET.Element]:
    cur = elem
    for name in names:
        cur = _child(cur, name)
        if cur is None:
            return None
    return cur


def _path_text(elem: Optional[ET.Element], *names: str) -> Optional[str]:
    node = _path(elem, *names)
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def _find(elem: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if elem is None:
        return None
    for node in elem.iter():
        if _local(node.tag) == name:
            return node
    return None


def _int_or_none(value: Optional[str]) -> Optional[int]:
    try:
        return int(float(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _children(elem: Optional[ET.Element], name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [child for child in elem if _local(child.tag) == name]


def _text_children(elem: Optional[ET.Element], name: str) -> list[str]:
    return [(child.text or '').strip() for child in _children(elem, name) if child.text]


def _range_of(node: Optional[ET.Element]) -> Optional[dict]:
    if node is None:
        return None
    lo = _float_or_none(_path_text(node, 'Min'))
    hi = _float_or_none(_path_text(node, 'Max'))
    if lo is None or hi is None:
        return None
    return {'min': lo, 'max': hi}


def _host_for_url(host: str) -> str:
    return f'[{host}]' if ':' in host and not host.startswith('[') else host


class OnvifClient:
    def __init__(
            self,
            ip: str,
            port: int = 80,
            username: Optional[str] = None,
            password: Optional[str] = None,
            timeout: tuple[float, float] = (3.0, 4.0),
    ):
        self.ip = ip
        self.port = port or 80
        self.username = username or None
        self.password = password
        self.timeout = timeout
        self.device_url = f'http://{_host_for_url(self.ip)}:{self.port}/onvif/device_service'
        self._time_offset: Optional[timedelta] = None
        self._use_digest = False
        self._caps: Optional[dict] = None

    # ---------- транспорт ----------

    def _auth(self):
        if self._use_digest and self.username:
            return HTTPDigestAuth(self.username, self.password or '')
        return None

    def _post(self, url: str, data: bytes, headers: dict) -> requests.Response:
        return requests.post(url, data=data, headers=headers, timeout=self.timeout, auth=self._auth())

    def _call(self, url: str, namespace: str, action: str, body: str, security: bool = True) -> ET.Element:
        if security and self.username and self._time_offset is None:
            self._sync_time()

        header = self._security_header() if security and self.username else ''
        envelope = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<s:Envelope xmlns:s="{SOAP_NS}">'
            f'<s:Header>{header}</s:Header>'
            f'<s:Body>{body}</s:Body>'
            f'</s:Envelope>'
        )
        action_uri = f'{namespace}/{action}'
        headers = {
            'Content-Type': f'application/soap+xml; charset=utf-8; action="{action_uri}"',
            'SOAPAction': f'"{action_uri}"',
        }
        data = envelope.encode('utf-8')
        try:
            response = self._post(url, data, headers)
            # Часть камер требует HTTP Digest дополнительно к WS-Security.
            if response.status_code == 401 and security and self.username and not self._use_digest:
                self._use_digest = True
                response = self._post(url, data, headers)
        except requests.RequestException as e:
            raise OnvifError(f'ONVIF device is unreachable ({e.__class__.__name__})')
        return self._parse_response(response)

    @staticmethod
    def _parse_response(response: requests.Response) -> ET.Element:
        raw = response.text
        upper = raw[:2048].upper()
        if '<!DOCTYPE' in upper or '<!ENTITY' in upper:
            raise OnvifError('Device returned unsafe XML')
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            if response.status_code >= 400:
                raise OnvifError(f'ONVIF HTTP error {response.status_code}')
            raise OnvifError('Device returned non-ONVIF response')

        fault = _find(root, 'Fault')
        if fault is not None:
            reason = _path_text(fault, 'Reason', 'Text') or _path_text(fault, 'faultstring')
            code = _path_text(fault, 'Code', 'Value') or _path_text(fault, 'faultcode')
            raise OnvifError(reason or code or 'ONVIF SOAP fault')
        if response.status_code >= 400:
            raise OnvifError(f'ONVIF HTTP error {response.status_code}')
        return root

    # ---------- авторизация и время ----------

    def _sync_time(self) -> None:
        self._time_offset = timedelta(0)
        key = (self.ip, self.port)
        now = time.monotonic()
        with _time_offsets_lock:
            cached = _time_offsets.get(key)
        if cached is not None and cached[0] > now:
            self._time_offset = cached[1]
            return
        try:
            root = self._call(
                self.device_url, DEVICE_NS, 'GetSystemDateAndTime',
                f'<tds:GetSystemDateAndTime xmlns:tds="{DEVICE_NS}"/>',
                security=False,
            )
            utc = _find(root, 'UTCDateTime')
            device_now = self._parse_datetime(utc)
            if device_now is not None:
                local_now = datetime.now(timezone.utc).replace(tzinfo=None)
                self._time_offset = device_now - local_now
                with _time_offsets_lock:
                    _time_offsets[key] = (now + _TIME_OFFSET_TTL, self._time_offset)
        except OnvifError:
            # Часы камеры не получены — работаем по локальному времени.
            pass

    @staticmethod
    def _parse_datetime(elem: Optional[ET.Element]) -> Optional[datetime]:
        if elem is None:
            return None

        def num(name: str) -> int:
            node = _find(elem, name)
            return int((node.text or '0').strip()) if node is not None else 0

        try:
            return datetime(num('Year'), num('Month'), num('Day'), num('Hour'), num('Minute'), num('Second'))
        except ValueError:
            return None

    def _security_header(self) -> str:
        offset = self._time_offset or timedelta(0)
        created = (datetime.now(timezone.utc).replace(tzinfo=None) + offset).strftime('%Y-%m-%dT%H:%M:%SZ')
        nonce = os.urandom(16)
        digest = base64.b64encode(
            hashlib.sha1(nonce + created.encode('utf-8') + (self.password or '').encode('utf-8')).digest()
        ).decode('ascii')
        nonce_b64 = base64.b64encode(nonce).decode('ascii')
        return (
            f'<wsse:Security xmlns:wsse="{WSSE_NS}" xmlns:wsu="{WSU_NS}">'
            f'<wsse:UsernameToken>'
            f'<wsse:Username>{escape(self.username or "")}</wsse:Username>'
            f'<wsse:Password Type="{PASSWORD_DIGEST_TYPE}">{digest}</wsse:Password>'
            f'<wsse:Nonce EncodingType="{NONCE_ENCODING_TYPE}">{nonce_b64}</wsse:Nonce>'
            f'<wsu:Created>{created}</wsu:Created>'
            f'</wsse:UsernameToken>'
            f'</wsse:Security>'
        )

    # ---------- устройство и сервисы ----------

    def get_device_information(self) -> dict:
        root = self._call(
            self.device_url, DEVICE_NS, 'GetDeviceInformation',
            f'<tds:GetDeviceInformation xmlns:tds="{DEVICE_NS}"/>',
        )
        resp = _find(root, 'GetDeviceInformationResponse') or root

        def field(name: str) -> str:
            node = _find(resp, name)
            return (node.text or '').strip() if node is not None else ''

        return {
            'manufacturer': field('Manufacturer'),
            'model': field('Model'),
            'firmware': field('FirmwareVersion'),
            'serial': field('SerialNumber'),
            'hardware_id': field('HardwareId'),
        }

    def get_services(self) -> list[dict]:
        root = self._call(
            self.device_url, DEVICE_NS, 'GetServices',
            f'<tds:GetServices xmlns:tds="{DEVICE_NS}">'
            f'<tds:IncludeCapability>false</tds:IncludeCapability>'
            f'</tds:GetServices>',
        )
        services = []
        for node in root.iter():
            if _local(node.tag) != 'Service':
                continue
            namespace = _path_text(node, 'Namespace')
            xaddr = _path_text(node, 'XAddr')
            if namespace and xaddr:
                services.append({'namespace': namespace, 'xaddr': xaddr})
        return services

    def get_capabilities(self) -> dict:
        root = self._call(
            self.device_url, DEVICE_NS, 'GetCapabilities',
            f'<tds:GetCapabilities xmlns:tds="{DEVICE_NS}">'
            f'<tds:Category>All</tds:Category>'
            f'</tds:GetCapabilities>',
        )
        caps = _find(root, 'Capabilities')
        if caps is None:
            raise OnvifError('ONVIF capabilities not found')
        result = {}
        for key in ('Device', 'Media', 'PTZ', 'Events', 'Imaging'):
            node = _child(caps, key)
            result[key.lower()] = _path_text(node, 'XAddr') if node is not None else None
        return result

    def discover(self) -> dict:
        if self._caps is not None:
            return self._caps

        services: list[dict] = []
        try:
            services = self.get_services()
        except OnvifError:
            services = []

        caps: dict = {}
        try:
            caps = self.get_capabilities()
        except OnvifError:
            if not services:
                raise

        def service(xaddr_only: bool = True, match: str = ''):
            for item in services:
                if match in item['namespace'].lower():
                    return item['xaddr'] if xaddr_only else item
            return None

        media = caps.get('media') or service(match='/media/wsdl')
        device = caps.get('device') or self.device_url
        events = caps.get('events') or service(match='/events/wsdl')

        ptz_services = [s for s in services if '/ptz/wsdl' in s['namespace'].lower()]
        ptz = caps.get('ptz')
        ptz_ns = None
        if ptz_services:
            preferred = next((s for s in ptz_services if '/ver20/' in s['namespace'].lower()), ptz_services[0])
            ptz = preferred['xaddr']
            ptz_ns = preferred['namespace']
        elif ptz:
            if '/ver20/' in ptz:
                ptz_ns = PTZ20_NS
            elif '/ver10/' in ptz:
                ptz_ns = PTZ10_NS
            else:
                # Без GetServices устройство, скорее всего, старого поколения (ver10).
                ptz_ns = PTZ10_NS if not services else PTZ20_NS

        imaging_services = [s for s in services if '/imaging/wsdl' in s['namespace'].lower()]
        imaging = caps.get('imaging')
        imaging_ns = None
        if imaging_services:
            preferred = next((s for s in imaging_services if '/ver20/' in s['namespace'].lower()), imaging_services[0])
            imaging = preferred['xaddr']
            imaging_ns = preferred['namespace']
        elif imaging:
            imaging_ns = IMAGING20_NS if '/ver20/' in imaging else IMAGING10_NS

        if not media:
            raise OnvifError('ONVIF media service not found')

        self._caps = {
            'device': device,
            'media': media,
            'ptz': ptz,
            'ptz_ns': ptz_ns,
            'events': events,
            'imaging': imaging,
            'imaging_ns': imaging_ns,
            'services': services,
        }
        return self._caps

    # ---------- медиа ----------

    def get_profiles(self) -> list[dict]:
        caps = self.discover()
        root = self._call(
            caps['media'], MEDIA_NS, 'GetProfiles',
            f'<trt:GetProfiles xmlns:trt="{MEDIA_NS}"/>',
        )
        profiles = []
        for node in root.iter():
            if _local(node.tag) != 'Profiles':
                continue
            token = node.attrib.get('token')
            if not token:
                continue
            ptz_cfg = _child(node, 'PTZConfiguration')
            vs_cfg = _child(node, 'VideoSourceConfiguration')
            profiles.append({
                'token': token,
                'name': _path_text(node, 'Name') or token,
                'encoding': _path_text(node, 'VideoEncoderConfiguration', 'Encoding'),
                'width': _int_or_none(_path_text(node, 'VideoEncoderConfiguration', 'Resolution', 'Width')),
                'height': _int_or_none(_path_text(node, 'VideoEncoderConfiguration', 'Resolution', 'Height')),
                'fps': _float_or_none(_path_text(node, 'VideoEncoderConfiguration', 'RateControl', 'FrameRateLimit')),
                'ptz_config_token': ptz_cfg.attrib.get('token') if ptz_cfg is not None else None,
                'video_source_config_token': vs_cfg.attrib.get('token') if vs_cfg is not None else None,
                'video_source_token': _path_text(vs_cfg, 'SourceToken') if vs_cfg is not None else None,
            })
        return profiles

    def get_stream_uri(self, profile_token: str) -> str:
        caps = self.discover()
        body = (
            f'<trt:GetStreamUri xmlns:trt="{MEDIA_NS}" xmlns:tt="{SCHEMA_NS}">'
            f'<trt:StreamSetup>'
            f'<tt:Stream>RTP-Unicast</tt:Stream>'
            f'<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>'
            f'</trt:StreamSetup>'
            f'<trt:ProfileToken>{escape(str(profile_token))}</trt:ProfileToken>'
            f'</trt:GetStreamUri>'
        )
        root = self._call(caps['media'], MEDIA_NS, 'GetStreamUri', body)
        media_uri = _find(root, 'MediaUri')
        uri = _path_text(media_uri, 'Uri') if media_uri is not None else None
        if not uri:
            raise OnvifError('ONVIF device returned no stream URI')
        return uri

    # ---------- PTZ ----------

    def resolve_ptz(self) -> Optional[PtzTarget]:
        caps = self.discover()
        if not caps.get('ptz') or not caps.get('ptz_ns'):
            return None
        profiles = self.get_profiles()
        if not profiles:
            return None
        profile = next((p for p in profiles if p.get('ptz_config_token')), None) or profiles[0]
        target = PtzTarget(
            xaddr=caps['ptz'],
            namespace=caps['ptz_ns'],
            profile_token=profile['token'],
        )
        zoom_supported = True
        try:
            zoom_supported = self._ptz_zoom_supported(target, profile.get('ptz_config_token'))
        except OnvifError:
            # Не смогли прочитать конфигурацию — не скрываем зум ошибочно
            zoom_supported = True
        return PtzTarget(
            xaddr=target.xaddr,
            namespace=target.namespace,
            profile_token=target.profile_token,
            zoom_supported=zoom_supported,
        )

    def _ptz_zoom_supported(self, target: PtzTarget, config_token: Optional[str]) -> bool:
        body = f'<tptz:GetConfigurations xmlns:tptz="{target.namespace}"/>'
        root = self._call(target.xaddr, target.namespace, 'GetConfigurations', body)
        configs: dict[str, bool] = {}
        for node in root.iter():
            if _local(node.tag) != 'PTZConfiguration':
                continue
            token = node.attrib.get('token') or ''
            zoom = any(
                _local(el.tag) in _ZOOM_CONFIG_TAGS
                for el in node.iter()
                if el is not node
            )
            configs[token] = zoom
        if not configs:
            return True
        if config_token and config_token in configs:
            return configs[config_token]
        return any(configs.values())

    def _ptz_call(self, target: PtzTarget, action: str, body: str) -> ET.Element:
        return self._call(target.xaddr, target.namespace, action, body)

    def get_presets(self, target: PtzTarget) -> list[dict]:
        body = (
            f'<tptz:GetPresets xmlns:tptz="{target.namespace}">'
            f'<tptz:ProfileToken>{escape(target.profile_token)}</tptz:ProfileToken>'
            f'</tptz:GetPresets>'
        )
        root = self._ptz_call(target, 'GetPresets', body)
        presets = []
        for node in root.iter():
            if _local(node.tag) != 'Preset':
                continue
            token = node.attrib.get('token')
            if not token:
                continue
            presets.append({'token': token, 'name': _path_text(node, 'Name') or token})
        return presets

    def continuous_move(self, target: PtzTarget, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        velocity = ''
        if x or y:
            velocity += f'<tt:PanTilt x="{x:.2f}" y="{y:.2f}"/>'
        if z:
            velocity += f'<tt:Zoom x="{z:.2f}"/>'
        if not velocity:
            return
        body = (
            f'<tptz:ContinuousMove xmlns:tptz="{target.namespace}" xmlns:tt="{SCHEMA_NS}">'
            f'<tptz:ProfileToken>{escape(target.profile_token)}</tptz:ProfileToken>'
            f'<tptz:Velocity>{velocity}</tptz:Velocity>'
            f'</tptz:ContinuousMove>'
        )
        self._ptz_call(target, 'ContinuousMove', body)

    def stop_ptz(self, target: PtzTarget, pan_tilt: bool = True, zoom: bool = True) -> None:
        body = (
            f'<tptz:Stop xmlns:tptz="{target.namespace}">'
            f'<tptz:ProfileToken>{escape(target.profile_token)}</tptz:ProfileToken>'
            f'<tptz:PanTilt>{"true" if pan_tilt else "false"}</tptz:PanTilt>'
            f'<tptz:Zoom>{"true" if zoom else "false"}</tptz:Zoom>'
            f'</tptz:Stop>'
        )
        self._ptz_call(target, 'Stop', body)

    def goto_preset(self, target: PtzTarget, preset_token: str) -> None:
        body = (
            f'<tptz:GotoPreset xmlns:tptz="{target.namespace}">'
            f'<tptz:ProfileToken>{escape(target.profile_token)}</tptz:ProfileToken>'
            f'<tptz:PresetToken>{escape(str(preset_token))}</tptz:PresetToken>'
            f'</tptz:GotoPreset>'
        )
        self._ptz_call(target, 'GotoPreset', body)

    # ---------- Imaging ----------

    def _imaging_context(self) -> tuple[str, str, str]:
        caps = self.discover()
        xaddr = caps.get('imaging')
        ns = caps.get('imaging_ns')
        if not xaddr or not ns:
            raise OnvifUnsupportedError('Camera does not support ONVIF imaging')
        profiles = self.get_profiles()
        token = next((p.get('video_source_token') for p in profiles if p.get('video_source_token')), None)
        if not token:
            raise OnvifUnsupportedError('ONVIF video source not found')
        return xaddr, ns, token

    def _imaging_call(self, xaddr: str, ns: str, token: str, action: str, payload: str = '') -> ET.Element:
        body = (
            f'<timg:{action} xmlns:timg="{ns}">'
            f'<timg:VideoSourceToken>{escape(token)}</timg:VideoSourceToken>'
            f'{payload}</timg:{action}>'
        )
        return self._call(xaddr, ns, action, body)

    @staticmethod
    def _parse_imaging_settings(elem: ET.Element) -> dict:
        return {
            'brightness': _float_or_none(_path_text(elem, 'Brightness')),
            'contrast': _float_or_none(_path_text(elem, 'Contrast')),
            'saturation': _float_or_none(_path_text(elem, 'ColorSaturation')),
            'sharpness': _float_or_none(_path_text(elem, 'Sharpness')),
            'backlight_mode': _path_text(elem, 'BacklightCompensation', 'Mode'),
            'backlight_level': _float_or_none(_path_text(elem, 'BacklightCompensation', 'Level')),
            'exposure_mode': _path_text(elem, 'Exposure', 'Mode'),
            'wide_dynamic_range_mode': _path_text(elem, 'WideDynamicRange', 'Mode'),
            'wide_dynamic_range_level': _float_or_none(_path_text(elem, 'WideDynamicRange', 'Level')),
            'white_balance_mode': _path_text(elem, 'WhiteBalance', 'Mode'),
            'ir_cut_filter': _path_text(elem, 'IrCutFilter'),
        }

    @staticmethod
    def _parse_imaging_options(elem: Optional[ET.Element]) -> dict:
        if elem is None:
            return {}
        backlight = _child(elem, 'BacklightCompensation')
        wdr = _child(elem, 'WideDynamicRange')
        return {
            'brightness': _range_of(_child(elem, 'Brightness')),
            'contrast': _range_of(_child(elem, 'Contrast')),
            'saturation': _range_of(_child(elem, 'ColorSaturation')),
            'sharpness': _range_of(_child(elem, 'Sharpness')),
            'backlight_level': _range_of(_child(backlight, 'Level')) if backlight is not None else None,
            'wide_dynamic_range_level': _range_of(_child(wdr, 'Level')) if wdr is not None else None,
            'backlight_modes': _text_children(backlight, 'Mode'),
            'exposure_modes': _text_children(_child(elem, 'Exposure'), 'Mode'),
            'wide_dynamic_range_modes': _text_children(wdr, 'Mode'),
            'white_balance_modes': _text_children(_child(elem, 'WhiteBalance'), 'Mode'),
            'ir_cut_filters': _text_children(elem, 'IrCutFilterModes'),
        }

    def get_imaging_info(self) -> dict:
        xaddr, ns, token = self._imaging_context()
        settings_root = self._imaging_call(xaddr, ns, token, 'GetImagingSettings')
        settings_el = _find(settings_root, 'ImagingSettings')
        if settings_el is None:
            raise OnvifError('ONVIF imaging settings not found')
        options_root = self._imaging_call(xaddr, ns, token, 'GetOptions')
        options_el = _find(options_root, 'ImagingOptions')
        return {
            'settings': self._parse_imaging_settings(settings_el),
            'options': self._parse_imaging_options(options_el),
        }

    @staticmethod
    def _apply_imaging_patch(settings_el: ET.Element, patch: dict) -> ET.Element:
        def ensure_child(parent: ET.Element, name: str) -> ET.Element:
            node = _child(parent, name)
            if node is None:
                node = ET.SubElement(parent, f'{{{SCHEMA_NS}}}{name}')
            return node

        def set_value(parent: ET.Element, name: str, value) -> None:
            node = ensure_child(parent, name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                node.text = f'{float(value):g}'
            else:
                node.text = str(value)

        simple = {
            'brightness': 'Brightness',
            'contrast': 'Contrast',
            'saturation': 'ColorSaturation',
            'sharpness': 'Sharpness',
            'ir_cut_filter': 'IrCutFilter',
        }
        nested = {
            'backlight_mode': ('BacklightCompensation', 'Mode'),
            'backlight_level': ('BacklightCompensation', 'Level'),
            'exposure_mode': ('Exposure', 'Mode'),
            'wide_dynamic_range_mode': ('WideDynamicRange', 'Mode'),
            'wide_dynamic_range_level': ('WideDynamicRange', 'Level'),
            'white_balance_mode': ('WhiteBalance', 'Mode'),
        }
        for key, name in simple.items():
            value = patch.get(key)
            if value is not None:
                set_value(settings_el, name, value)
        for key, (parent_name, child_name) in nested.items():
            value = patch.get(key)
            if value is not None:
                parent = ensure_child(settings_el, parent_name)
                set_value(parent, child_name, value)
        return settings_el

    def update_imaging(self, patch: dict) -> dict:
        xaddr, ns, token = self._imaging_context()
        settings_root = self._imaging_call(xaddr, ns, token, 'GetImagingSettings')
        settings_el = _find(settings_root, 'ImagingSettings')
        if settings_el is None:
            raise OnvifError('ONVIF imaging settings not found')
        settings_el = self._apply_imaging_patch(settings_el, patch)
        fragment = ET.tostring(settings_el, encoding='unicode')
        body = (
            f'<timg:SetImagingSettings xmlns:timg="{ns}">'
            f'<timg:VideoSourceToken>{escape(token)}</timg:VideoSourceToken>'
            f'{fragment}</timg:SetImagingSettings>'
        )
        self._call(xaddr, ns, 'SetImagingSettings', body)
        return self.get_imaging_info()

    # ---------- OSD ----------

    def _osd_context(self) -> tuple[str, str]:
        caps = self.discover()
        media = caps.get('media')
        if not media:
            raise OnvifUnsupportedError('ONVIF media service not found')
        profiles = self.get_profiles()
        config_token = next(
            (p.get('video_source_config_token') for p in profiles if p.get('video_source_config_token')),
            None,
        )
        if not config_token:
            raise OnvifUnsupportedError('ONVIF video source configuration not found')
        return media, config_token

    @staticmethod
    def _parse_osd_options(elem: ET.Element) -> dict:
        maximum = _child(elem, 'MaximumNumberOfOSDs')
        attrs = maximum.attrib if maximum is not None else {}

        def int_attr(name: str) -> int:
            try:
                return int(float(attrs.get(name, 0)))
            except (TypeError, ValueError):
                return 0

        text_option = _child(elem, 'TextOption')
        return {
            'total': int_attr('Total'),
            'plain_text': int_attr('PlainText'),
            'date': int_attr('Date'),
            'time': int_attr('Time'),
            'datetime': int_attr('DateAndTime'),
            'image': int_attr('Image'),
            'types': _text_children(elem, 'Type'),
            'positions': _text_children(elem, 'PositionOption'),
            'text_types': _text_children(text_option, 'Type'),
            'date_formats': _text_children(text_option, 'DateFormat'),
            'time_formats': _text_children(text_option, 'TimeFormat'),
            'font_size_min': _int_or_none(_path_text(text_option, 'FontSizeRange', 'Min')) if text_option is not None else None,
            'font_size_max': _int_or_none(_path_text(text_option, 'FontSizeRange', 'Max')) if text_option is not None else None,
        }

    @staticmethod
    def _parse_osd(node: ET.Element) -> dict:
        pos = _child(node, 'Position')
        pos_el = _child(pos, 'Pos') if pos is not None else None
        text = _child(node, 'TextString')
        return {
            'token': node.attrib.get('token', ''),
            'type': _path_text(node, 'Type') or 'Text',
            'text_type': _path_text(text, 'Type') if text is not None else None,
            'plain_text': _path_text(text, 'PlainText') if text is not None else None,
            'date_format': _path_text(text, 'DateFormat') if text is not None else None,
            'time_format': _path_text(text, 'TimeFormat') if text is not None else None,
            'position_type': _path_text(pos, 'Type') if pos is not None else None,
            'x': _float_or_none(pos_el.attrib.get('x')) if pos_el is not None else None,
            'y': _float_or_none(pos_el.attrib.get('y')) if pos_el is not None else None,
        }

    def get_osd_info(self) -> dict:
        media, config_token = self._osd_context()
        options_body = (
            f'<trt:GetOSDOptions xmlns:trt="{MEDIA_NS}">'
            f'<trt:VideoSourceConfigurationToken>{escape(config_token)}</trt:VideoSourceConfigurationToken>'
            f'</trt:GetOSDOptions>'
        )
        options_root = self._call(media, MEDIA_NS, 'GetOSDOptions', options_body)
        options_el = _find(options_root, 'OSDOptions')
        if options_el is None:
            raise OnvifUnsupportedError('Camera does not support ONVIF OSD')
        osds_root = self._call(media, MEDIA_NS, 'GetOSDs', f'<trt:GetOSDs xmlns:trt="{MEDIA_NS}"/>')
        osds = [self._parse_osd(node) for node in osds_root.iter() if _local(node.tag) == 'OSDs']
        return {
            'options': self._parse_osd_options(options_el),
            'osds': osds,
            'video_source_config_token': config_token,
        }

    @staticmethod
    def _osd_payload(config_token: str, data: dict) -> str:
        position_type = data.get('position_type') or 'UpperLeft'
        x, y = data.get('x'), data.get('y')
        position_xml = f'<tt:Position><tt:Type>{escape(position_type)}</tt:Type>'
        if x is not None and y is not None:
            position_xml += f'<tt:Pos x="{float(x):g}" y="{float(y):g}"/>'
        position_xml += '</tt:Position>'

        text_type = data.get('text_type') or 'Plain'
        text_xml = f'<tt:TextString><tt:Type>{escape(text_type)}</tt:Type>'
        if text_type == 'Plain':
            text_xml += f'<tt:PlainText>{escape(data.get("plain_text") or "")}</tt:PlainText>'
        else:
            if data.get('date_format'):
                text_xml += f'<tt:DateFormat>{escape(data["date_format"])}</tt:DateFormat>'
            if data.get('time_format'):
                text_xml += f'<tt:TimeFormat>{escape(data["time_format"])}</tt:TimeFormat>'
        text_xml += '</tt:TextString>'

        return (
            f'<tt:VideoSourceConfigurationToken>{escape(config_token)}</tt:VideoSourceConfigurationToken>'
            f'<tt:Type>{escape(data.get("type") or "Text")}</tt:Type>'
            f'{position_xml}{text_xml}'
        )

    def save_osd(self, data: dict) -> None:
        media, config_token = self._osd_context()
        payload = self._osd_payload(config_token, data)
        token = data.get('token')
        if token:
            body = (
                f'<trt:SetOSD xmlns:trt="{MEDIA_NS}" xmlns:tt="{SCHEMA_NS}">'
                f'<trt:OSD token="{escape(token)}">{payload}</trt:OSD>'
                f'</trt:SetOSD>'
            )
            self._call(media, MEDIA_NS, 'SetOSD', body)
        else:
            body = (
                f'<trt:CreateOSD xmlns:trt="{MEDIA_NS}" xmlns:tt="{SCHEMA_NS}">'
                f'<trt:OSD>{payload}</trt:OSD>'
                f'</trt:CreateOSD>'
            )
            self._call(media, MEDIA_NS, 'CreateOSD', body)

    def delete_osd(self, token: str) -> None:
        media, _ = self._osd_context()
        body = (
            f'<trt:DeleteOSD xmlns:trt="{MEDIA_NS}">'
            f'<trt:OSDToken>{escape(token)}</trt:OSDToken>'
            f'</trt:DeleteOSD>'
        )
        self._call(media, MEDIA_NS, 'DeleteOSD', body)
