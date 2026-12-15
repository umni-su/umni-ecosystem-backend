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
import time
from datetime import datetime
from typing import Union, Any, Optional

from classes.devices.device_registry import device_registry
from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from models.device_model import DeviceUpdateModel
from models.device_model_relations import DeviceModelWithRelations
from models.device_netif import DeviceNetifBase
from models.sensor_model import SensorModelWithDevice, SensorUpdateModel, SensorCreateModel
from plugins.core.umni_devices.classes.device_auth import (
    get_token, make_client, umni_meta, update_umni_meta, AUTH_OK, AUTH_NONE, AUTH_REQUIRED
)
from plugins.core.umni_devices.classes.device_rest_commands import SettingCapability, HTTPError, OpenthermState
from plugins.core.umni_devices.classes.opentherm_sensors import build_opentherm_sensors
from plugins.core.umni_devices.models.mdns_models import MDNSDevice
from repositories.device_repository import DeviceRepository
from repositories.sensor_repository import SensorRepository


class DeviceSynchronizer:
    def __init__(self, mdns_info: MDNSDevice, device: DeviceModelWithRelations,
                 allow_bearer_fallback: bool = False, device_type: str = 'umni_devices',
                 poll_opentherm: bool = True):
        self.mdns_info = mdns_info
        self.device = device
        self.device_type = device_type
        self.poll_opentherm = poll_opentherm
        self.opentherm_attempted = False
        self.api = make_client(
            ip=mdns_info.ip,
            token=get_token(device.meta),
            protocol=mdns_info.protocol,
            allow_bearer_fallback=allow_bearer_fallback,
        )

    def _sync_title_from_mdns(self):
        """Обновить title из mDNS TXT (доступен даже если устройство защищено токеном)."""
        title = self.mdns_info.title
        if not title or title == self.device.title:
            return
        DeviceRepository.update_device(
            self.device.id,
            DeviceUpdateModel(id=self.device.id, title=title)
        )
        self.device.title = title

    def _set_auth_state(self, state: str):
        auth_mode = self.api.last_auth_mode
        current = umni_meta(self.device.meta)
        if current.get('auth') == state and (auth_mode is None or current.get('auth_mode') == auth_mode):
            return
        meta = update_umni_meta(self.device.meta, auth=state, auth_mode=auth_mode)
        DeviceRepository.update_device_meta(self.device.id, meta)
        self.device.meta = meta

    def sync_device(self):
        res = self.save_systeminfo()
        if res:
            self.save_sensors()

    def get_system_info(self):
        return self.api.get_system_info()

    def save_systeminfo(self) -> bool:
        try:
            system_info = self.get_system_info()
            systeminfo_data = system_info.data
            if system_info.success is True:
                # Имя устройства задаётся централизованно в umni-uni tool:
                # systeminfo — основной источник, mDNS TXT — резерв.
                title = systeminfo_data.title or self.mdns_info.title
                fw_ver = systeminfo_data.fw_ver

                device_registry.register_device(
                    plugin_id=self.device.plugin_id,
                    name=systeminfo_data.hostname,
                    external_id=systeminfo_data.hostname,
                    device_type=self.device_type,
                    capabilities=systeminfo_data.capabilities,
                    free_heap=systeminfo_data.heap.free,
                    total_heap=systeminfo_data.heap.total,
                    title=title,
                    fw_ver=fw_ver,
                )
                # Не ждём следующего health-check, чтобы создать сенсоры сразу.
                self.device.capabilities = list(systeminfo_data.capabilities)
                if systeminfo_data.networks:
                    for net in systeminfo_data.networks:
                        ni = DeviceNetifBase(
                            device_id=self.device.id,
                            name=net.name,
                            mac=net.mac,
                            ip=net.ip,
                            mask=net.mask,
                            gw=net.gw,
                            last_sync=datetime.now()
                        )
                        DeviceRepository.save_network_interface(ni)
                self._set_auth_state(AUTH_OK if self.api.token else AUTH_NONE)
                Logger.debug(
                    f'DeviceSynchronizer ({self.device.id}, {self.device.external_id}) finished register device',
                    LoggerType.PLUGINS)
                return True
            return False
        except HTTPError as e:
            if e.status_code == 401:
                self._set_auth_state(AUTH_REQUIRED)
                self._sync_title_from_mdns()
            Logger.err(
                f'DeviceSynchronizer ({self.device.id}, {self.device.external_id}) failed to register device: {e}',
                LoggerType.PLUGINS)
            return False
        except Exception as e:
            Logger.err(
                f'DeviceSynchronizer ({self.device.id}, {self.device.external_id}) failed to register device: {e}',
                LoggerType.PLUGINS)
            return False

    @staticmethod
    def _normalize_value(value: Union[str | float | int | bool | None]):
        # Округляем как syslog-обработчик, иначе один и тот же замер из REST и
        # syslog отличается на хвосте float и даёт лишние точки истории.
        if isinstance(value, float):
            return round(value, 2)
        return value

    def _update_or_create_sensor(
            self,
            identifier: str,
            name: str,
            capability: str,
            stype: DeviceSensorTypeEnum,
            active: bool = True,
            value: Union[str | float | int | bool | None] = None,
            options: dict[str, Any] = None,
            unit: Optional[str] = None,
    ):
        try:
            value = self._normalize_value(value)
            sensor = SensorRepository.get_sensor_by_device_and_identifier(
                device_id=self.device.id,
                identifier=identifier,
            )
            # Update sensor
            if isinstance(sensor, SensorModelWithDevice):
                model = SensorUpdateModel.model_validate(
                    sensor.model_dump(exclude_none=True)
                )
                model.name = name
                model.capability = capability
                model.type = stype
                model.active = active
                model.last_sync = datetime.now()
                model.options = options
                if unit is not None:
                    model.unit = unit
                SensorRepository.update_sensor(model)
                sensor_id = sensor.id
            else:
                model = SensorCreateModel(
                    device_id=self.device.id,
                    type=stype.value,
                    capability=capability,
                    identifier=identifier,
                    active=active,
                    name=name,
                    last_sync=datetime.now(),
                    visible_name=name,
                    options=options,
                    photo=None,
                    unit=unit,
                    icon=None
                )
                created = SensorRepository.create_sensor(model)
                sensor_id = created.id if created else None
            if value is not None and sensor_id is not None:
                # Единственный путь, который обновляет значение и историю
                # (только при изменении значения).
                SensorRepository.update_sensor_value(sensor_id, value)
        except Exception as e:
            Logger.err(str(e), LoggerType.PLUGINS)

    def _save_opentherm_sensors(self, state: OpenthermState):
        """Сенсоры OpenTherm: активны только при связи с котлом."""
        SensorRepository.set_capability_active(
            device_id=self.device.id,
            capability=SettingCapability.OPENTHERM.value,
            active=False,
        )
        for sensor in build_opentherm_sensors(state):
            self._update_or_create_sensor(
                identifier=sensor.key,
                name=sensor.key,
                capability=SettingCapability.OPENTHERM.value,
                stype=sensor.stype,
                active=sensor.active,
                value=sensor.value,
                options=sensor.options,
                unit=sensor.unit,
            )

    def save_sensors(self):
        caps = self.device.capabilities  # Список строк: ['ntc', 'onewire', ...]

        for setting in SettingCapability:
            # Проверяем строку в списке строк
            if setting in caps:

                # Сопоставляем строку со строкой
                match setting:
                    case SettingCapability.OUTPUTS:
                        res = self.api.get_outputs_info()
                        if not res.success:
                            continue
                        for s in res.data.outputs:
                            identifier = f'out{s.index}'
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.OUTPUTS.value,
                                stype=DeviceSensorTypeEnum.SWITCH,
                                active=s.active,
                                value=s.state,
                                options={'index': s.index, 'port': s.port}
                            )

                        time.sleep(1)
                    case SettingCapability.OPENCOLLECTORS:
                        res = self.api.get_opencollectors_info()
                        if not res.success:
                            continue
                        for s in res.data.opencollectors:
                            identifier = f'oc{(s.index + 1)}'
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.OPENCOLLECTORS.value,
                                stype=DeviceSensorTypeEnum.SWITCH,
                                active=s.active,
                                value=s.state,
                                options={'index': s.index, 'port': s.index}
                            )
                        time.sleep(1)
                    case SettingCapability.INPUTS:
                        res = self.api.get_inputs_info()
                        if not res.success:
                            continue
                        for s in res.data.inputs:
                            identifier = f'inp{s.index}'
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.INPUTS.value,
                                stype=DeviceSensorTypeEnum.INPUT,
                                active=s.active,
                                value=s.state,
                                options={'index': s.index, 'port': s.port}
                            )
                        time.sleep(1)
                    case SettingCapability.AI:
                        res = self.api.get_adc_info()
                        if not res.success:
                            continue
                        for s in res.data.channels:
                            identifier = f'ai{(s.id + 1)}'  # case starts from 0
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.AI.value,
                                stype=DeviceSensorTypeEnum.AI,
                                active=s.active,
                                options={'id': s.id}
                            )
                        time.sleep(1)
                    case SettingCapability.ONEWIRE:
                        res = self.api.get_onewire_info()
                        if not res.success or res.data is None:
                            continue
                        for s in res.data:
                            self._update_or_create_sensor(
                                identifier=s.serial,
                                name=s.label or s.serial,
                                capability=SettingCapability.ONEWIRE.value,
                                stype=DeviceSensorTypeEnum.TEMPERATURE,
                                active=s.active,
                                value=s.temperature,
                                options={
                                    'serial': s.serial,
                                    'calibration': s.calibration,
                                    'type': s.type,
                                    'location': s.location,
                                },
                                unit='C',
                            )
                        time.sleep(1)
                    case SettingCapability.NTC:
                        res = self.api.get_ntc_info()
                        if not res.success:
                            continue
                        for s in res.data.channels:
                            identifier = f'ntc{(s.id + 1)}'
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.NTC.value,
                                stype=DeviceSensorTypeEnum.NTC,
                                active=s.active,
                                options={'id': s.id}
                            )
                        time.sleep(1)
                    case SettingCapability.RF433:
                        res = self.api.get_rf433_info()
                        if not res.success:
                            continue
                        for s in res.data.devices:
                            identifier = s.serial
                            self._update_or_create_sensor(
                                identifier=identifier,
                                name=s.label,
                                capability=SettingCapability.RF433.value,
                                stype=DeviceSensorTypeEnum.NUMBER,
                                active=True,
                                value=s.value,
                                options=s.model_dump()
                            )
                        time.sleep(1)
                    case SettingCapability.OPENTHERM:
                        if not self.poll_opentherm:
                            continue
                        self.opentherm_attempted = True
                        try:
                            res = self.api.get_opentherm_info()
                        except Exception as e:
                            Logger.err(
                                f'OpenTherm sync failed for {self.device.external_id}: {e}',
                                LoggerType.PLUGINS)
                            continue
                        if not res.success or res.data is None:
                            continue
                        self._save_opentherm_sensors(res.data.state)
                        time.sleep(1)
