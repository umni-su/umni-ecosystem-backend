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
from dataclasses import dataclass
from typing import Any, Optional

from classes.devices.device_sensor_type_enum import DeviceSensorTypeEnum
from plugins.core.umni_devices.classes.device_rest_commands import OpenthermState, OpenthermProperty


@dataclass(frozen=True)
class OpenthermSpec:
    """Описание сенсора OpenTherm. key = identifier и ключ записи в /api/settings."""
    key: str
    stype: DeviceSensorTypeEnum
    unit: Optional[str] = None
    always: bool = False
    value_key: Optional[str] = None


@dataclass
class OpenthermSensor:
    key: str
    stype: DeviceSensorTypeEnum
    value: Any
    active: bool
    unit: Optional[str]
    options: Optional[dict]


# hcr не добавляем: запись heat curve в прошивке пока не подключена.
# cool_en не добавляем по той же причине (меняется только NVS, без runtime-состояния).
OPENTHERM_SPECS: tuple[OpenthermSpec, ...] = (
    OpenthermSpec('en', DeviceSensorTypeEnum.SWITCH, always=True),
    OpenthermSpec('adapter_success', DeviceSensorTypeEnum.BOOLEAN, always=True),
    OpenthermSpec('is_fault', DeviceSensorTypeEnum.ALARM, always=True),
    OpenthermSpec('fault_code', DeviceSensorTypeEnum.NUMBER, always=True),
    OpenthermSpec('diagnostic', DeviceSensorTypeEnum.BOOLEAN, always=True),
    # Свитч-кнопка сброса: состояние берём из reset_available, запись шлёт /api/opentherm/reset.
    OpenthermSpec('reset', DeviceSensorTypeEnum.SWITCH, always=True, value_key='reset_available'),

    OpenthermSpec('ch_active', DeviceSensorTypeEnum.BOOLEAN),
    OpenthermSpec('dhw_active', DeviceSensorTypeEnum.BOOLEAN),
    OpenthermSpec('flame_on', DeviceSensorTypeEnum.BOOLEAN),
    OpenthermSpec('boiler_temperature', DeviceSensorTypeEnum.TEMPERATURE, 'C'),
    OpenthermSpec('return_temperature', DeviceSensorTypeEnum.TEMPERATURE, 'C'),
    OpenthermSpec('dhw_temperature', DeviceSensorTypeEnum.TEMPERATURE, 'C'),
    OpenthermSpec('outside_temperature', DeviceSensorTypeEnum.TEMPERATURE, 'C'),
    OpenthermSpec('modulation', DeviceSensorTypeEnum.FLOAT, '%'),
    OpenthermSpec('pressure', DeviceSensorTypeEnum.PRESSURE, 'bar'),
    OpenthermSpec('flow_rate', DeviceSensorTypeEnum.FLOAT, 'l/min'),

    OpenthermSpec('ch_en', DeviceSensorTypeEnum.SWITCH),
    OpenthermSpec('dhw_en', DeviceSensorTypeEnum.SWITCH),
    OpenthermSpec('otc_en', DeviceSensorTypeEnum.SWITCH),
    OpenthermSpec('ch2_en', DeviceSensorTypeEnum.SWITCH),
    OpenthermSpec('ch_sp', DeviceSensorTypeEnum.SETPOINT, 'C'),
    OpenthermSpec('dhw_sp', DeviceSensorTypeEnum.SETPOINT, 'C'),
    OpenthermSpec('mod', DeviceSensorTypeEnum.SETPOINT, '%'),
)


def _setpoint_options(key: str, prop: Optional[OpenthermProperty], state: OpenthermState) -> Optional[dict]:
    """Диапазон setpoint. UI ждёт options.values, старые хелперы — options.min/max."""
    bounds = None
    if prop is not None and prop.min is not None and prop.max is not None and prop.max > prop.min:
        bounds = (prop.min, prop.max)
    elif key == 'mod':
        bounds = (0, 100)
    elif key == 'ch_sp':
        bounds = (state.bounds.ch.min, state.bounds.ch.max)
    elif key == 'dhw_sp':
        bounds = (state.bounds.dhw.min, state.bounds.dhw.max)

    if bounds is None or bounds[1] <= bounds[0]:
        return None

    lo, hi = bounds
    return {
        'min': lo,
        'max': hi,
        'values': {'min': lo, 'max': hi, 'step': 1},
    }


def build_opentherm_sensors(state: OpenthermState) -> list[OpenthermSensor]:
    """Собрать сенсоры по properties. При обрыве связи данные не создаём, но
    существующие вызывает set_capability_active(False) в синхронизаторе."""
    sensors: list[OpenthermSensor] = []
    for spec in OPENTHERM_SPECS:
        prop = state.properties.get(spec.key)
        if not (spec.always or (prop is not None and prop.supported)):
            continue

        value = getattr(state, spec.value_key or spec.key, None)
        if value is None:
            continue

        options = None
        if spec.stype is DeviceSensorTypeEnum.SETPOINT:
            options = _setpoint_options(spec.key, prop, state)
            if options is None:
                continue

        sensors.append(OpenthermSensor(
            key=spec.key,
            stype=spec.stype,
            value=value,
            # en оставляем активным, иначе при выключенном модуле его не включить из UI.
            active=state.adapter_success or spec.key == 'en',
            unit=(prop.unit if prop is not None and prop.unit else spec.unit),
            options=options,
        ))
    return sensors
