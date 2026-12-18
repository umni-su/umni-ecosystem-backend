#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ZoneMode = Literal['observe', 'assist', 'quiet']
EntityType = Literal['camera', 'camera_area', 'sensor', 'device']
BindingRole = Literal[
    'eye', 'zone', 'presence', 'door',
    'environment', 'actuator', 'indicator', 'controller'
]
RuleTrigger = Literal[
    'person_in_zone', 'door_left_open',
    'sensor_threshold', 'schedule', 'voice_intent'
]
RuleActionType = Literal['notify', 'voice', 'impulse', 'light', 'mode']


class PresenceRuleAction(BaseModel):
    type: RuleActionType
    settings: dict[str, Any] = Field(default_factory=dict)


class PresenceBindingInput(BaseModel):
    entity_type: EntityType
    entity_id: int = Field(gt=0)
    role: BindingRole = 'presence'
    active: bool = True
    settings: dict[str, Any] = Field(default_factory=dict)


class PresenceBindingModel(PresenceBindingInput):
    id: int
    zone_id: int
    entity_name: str
    entity_online: bool | None = None
    entity_value: str | None = None
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class PresenceRuleInput(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    trigger: RuleTrigger
    conditions: dict[str, Any] = Field(default_factory=dict)
    actions: list[PresenceRuleAction] = Field(min_length=1)
    enabled: bool = True


class PresenceRuleModel(PresenceRuleInput):
    id: int
    zone_id: int
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class PresenceZoneAliasInput(BaseModel):
    alias: str = Field(min_length=1, max_length=255)

    @field_validator('alias')
    @classmethod
    def strip_alias(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Alias must not be empty')
        return value


class PresenceZoneAliasModel(PresenceZoneAliasInput):
    id: int
    zone_id: int
    normalized: str
    is_builtin: bool = False
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class PresenceZoneInput(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    location_id: int | None = Field(default=None, gt=0)
    mode: ZoneMode = 'observe'
    active: bool = True
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator('name')
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Zone name must not be empty')
        return value


class PresenceZoneModel(PresenceZoneInput):
    id: int
    bindings: list[PresenceBindingModel] = Field(default_factory=list)
    rules: list[PresenceRuleModel] = Field(default_factory=list)
    aliases: list[PresenceZoneAliasModel] = Field(default_factory=list)
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)
