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

"""Быстрый поиск ONVIF-камер в локальной сети.

Сканирует локальные IPv4-подсети на стандартные ONVIF-порты и пробует
GetDeviceInformation без авторизации. Камеры, требующие логин/пароль,
возвращаются с requires_auth=True (их можно добавить и настроить в форме).
"""

import asyncio
import ipaddress
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree as ET

import psutil
import requests

from classes.onvif.client import OnvifClient, OnvifError
from classes.onvif.models import OnvifDiscoveredDeviceModel, OnvifDiscoverResponse

STANDARD_ONVIF_PORTS = (80, 2020, 8899, 8000, 8080)

_SYSTEM_TIME_BODY = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
    b'<s:Body><tds:GetSystemDateAndTime xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/></s:Body>'
    b'</s:Envelope>'
)
_SOAP_HEADERS = {'Content-Type': 'application/soap+xml; charset=utf-8'}

_VIRTUAL_IFACE_HINTS = (
    'vmnet', 'vethernet', 'loopback', 'openvpn', 'wsl',
    'default switch', 'hyper-v', 'virtual', 'bluetooth',
)
_SCAN_TIMEOUT = 0.25
_MAX_HOSTS = 2048
_PROBE_TIMEOUT = (0.8, 1.0)


def _local_subnets() -> list[ipaddress.IPv4Network]:
    nets: set[ipaddress.IPv4Network] = set()
    for name, addrs in psutil.net_if_addrs().items():
        lname = name.lower()
        if any(hint in lname for hint in _VIRTUAL_IFACE_HINTS):
            continue
        for addr in addrs:
            if addr.family != socket.AF_INET or not addr.netmask:
                continue
            try:
                iface = ipaddress.IPv4Interface(f'{addr.address}/{addr.netmask}')
            except ValueError:
                continue
            net = iface.network
            if net.is_loopback or net.is_link_local or net.is_multicast or not net.is_private:
                continue
            # Очень большие сети (VPN / корпоративные) не сканируем целиком
            if not (22 <= net.prefixlen <= 30):
                continue
            nets.add(net)

    result: list[ipaddress.IPv4Network] = []
    total = 0
    for net in sorted(nets, key=lambda n: (int(n.network_address), n.prefixlen)):
        hosts = max(0, net.num_addresses - 2)
        if total + hosts > _MAX_HOSTS:
            continue
        result.append(net)
        total += hosts
    return result


async def _scan_open_ports(hosts: list[ipaddress.IPv4Address], ports: tuple[int, ...]) -> list[tuple[str, int]]:
    semaphore = asyncio.Semaphore(400)
    found: list[tuple[str, int]] = []

    async def check(ip: ipaddress.IPv4Address, port: int) -> None:
        async with semaphore:
            writer = None
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(str(ip), port),
                    timeout=_SCAN_TIMEOUT,
                )
                found.append((str(ip), port))
            except Exception:
                pass
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass

    await asyncio.gather(*(check(ip, port) for ip in hosts for port in ports))
    return found


def _soap_probe(ip: str, port: int, path: str = '/onvif/device_service') -> requests.Response:
    return requests.post(
        f'http://{ip}:{port}{path}',
        data=_SYSTEM_TIME_BODY,
        headers=_SOAP_HEADERS,
        timeout=1.2,
    )


def _is_soap_onvif_response(response: requests.Response) -> bool:
    ctype = (response.headers.get('Content-Type') or '').lower()
    if 'soap+xml' not in ctype and 'text/xml' not in ctype:
        return False
    raw = response.text
    upper = raw[:2048].upper()
    if '<!DOCTYPE' in upper or '<!ENTITY' in upper:
        return False
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return False
    names = {el.tag.rsplit('}', 1)[-1] for el in root.iter() if isinstance(el.tag, str)}
    if 'SystemDateAndTime' in names or 'GetSystemDateAndTimeResponse' in names:
        return True
    return 'Fault' in names and 'onvif' in raw.lower()


def _probe_candidate(pair: tuple[str, int]) -> OnvifDiscoveredDeviceModel | None:
    ip, port = pair
    # Сначала убеждаемся, что порт отвечает именно ONVIF (SOAP), а не любым HTTP
    # с Basic-авторизацией (например, Kodi/медиаприставка на 8080).
    try:
        probe = _soap_probe(ip, port)
    except Exception:
        return None

    if probe.status_code == 200:
        if not _is_soap_onvif_response(probe):
            return None
    elif probe.status_code in (401, 403):
        if not _is_soap_onvif_response(probe):
            # Если такой же challenge отдаётся на произвольный путь — это
            # обычный HTTP-сервис с авторизацией, а не ONVIF.
            try:
                alt = _soap_probe(ip, port, '/onvif/__probe__')
            except Exception:
                return None
            challenge = probe.headers.get('WWW-Authenticate') or ''
            alt_challenge = alt.headers.get('WWW-Authenticate') or ''
            if (
                alt.status_code == probe.status_code
                and challenge
                and challenge == alt_challenge
                and not _is_soap_onvif_response(alt)
            ):
                return None
    else:
        return None

    try:
        client = OnvifClient(ip, port, None, None, timeout=_PROBE_TIMEOUT)
        info = client.get_device_information()
        return OnvifDiscoveredDeviceModel(
            ip=ip,
            port=port,
            manufacturer=info.get('manufacturer', ''),
            model=info.get('model', ''),
            firmware=info.get('firmware', ''),
            serial=info.get('serial', ''),
            requires_auth=False,
        )
    except OnvifError as e:
        # GetSystemDateAndTime уже подтвердил ONVIF; GetDeviceInformation
        # может требовать WS-Security/HTTP-авторизацию.
        msg = str(e)
        low = msg.lower()
        if any(word in low for word in ('401', '403', 'authorized', 'unauthorized', 'fault', 'security')):
            return OnvifDiscoveredDeviceModel(ip=ip, port=port, requires_auth=True)
        return None
    except Exception:
        return None


def discover_onvif() -> OnvifDiscoverResponse:
    started = time.monotonic()
    subnets = _local_subnets()
    hosts = [ip for net in subnets for ip in net.hosts()]
    open_ports = asyncio.run(_scan_open_ports(hosts, STANDARD_ONVIF_PORTS)) if hosts else []

    devices: list[OnvifDiscoveredDeviceModel] = []
    if open_ports:
        candidates = sorted(open_ports, key=lambda p: (ipaddress.IPv4Address(p[0]), p[1]))
        with ThreadPoolExecutor(max_workers=16) as pool:
            for device in pool.map(_probe_candidate, candidates):
                if device is not None:
                    devices.append(device)

    devices.sort(key=lambda d: (ipaddress.IPv4Address(d.ip), d.port))
    return OnvifDiscoverResponse(
        devices=devices,
        scanned_subnets=[str(net) for net in subnets],
        duration_ms=int((time.monotonic() - started) * 1000),
    )
