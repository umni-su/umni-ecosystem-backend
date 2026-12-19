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

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

VoiceStepType = Literal['device.set', 'camera.record', 'presence.mode']
VoiceStepScope = Literal['zone', 'house']
STEP_VALUES = {
    'device.set': ('on', 'off'),
    'camera.record': ('off', 'video', 'detection'),
    'presence.mode': ('observe', 'quiet', 'assist'),
}


class VoiceStep(BaseModel):
    type: VoiceStepType
    scope: VoiceStepScope = 'zone'
    value: str
    sensor_id: int | None = Field(default=None, gt=0)

    @model_validator(mode='after')
    def check_value(self):
        if self.value not in STEP_VALUES[self.type]:
            raise ValueError(f'Value «{self.value}» is not allowed for {self.type}')
        if self.sensor_id is not None and self.type != 'device.set':
            raise ValueError('Target sensor is allowed only for device.set')
        return self


class VoiceTextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    zone_id: int | None = Field(default=None, gt=0)


class VoiceInterpretResponse(BaseModel):
    text: str
    intent: str
    confidence: float = Field(ge=0.0, le=1.0)
    zone_id: int | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    reply: str


class VoiceCommandResponse(VoiceInterpretResponse):
    executed: bool = False
    action: str = 'none'


class VoiceProviderState(BaseModel):
    available: bool = False
    loaded: bool = False
    provider: str | None = None
    detail: str | None = None


class VoiceInterpretState(BaseModel):
    available: bool = True
    provider: str = 'builtin_rules'
    intents: list[str] = Field(default_factory=list)


class VoiceStatusModel(BaseModel):
    language: str = 'ru'
    stt: VoiceProviderState
    tts: VoiceProviderState
    interpretation: VoiceInterpretState
    voice_control: dict[str, Any] = Field(default_factory=dict)


class VoiceTranscriptionResponse(BaseModel):
    text: str
    provider: str
    language: str = 'ru'


class VoiceSynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    format: str = 'wav'


class VoiceIntentUpdate(BaseModel):
    enabled: bool


class VoiceIntentInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    priority: int = Field(default=50, ge=0, le=100)
    enabled: bool = True
    steps: list[VoiceStep] = Field(min_length=1)


class VoiceIntentCreate(VoiceIntentInput):
    code: str = Field(min_length=3, max_length=64, pattern=r'^[a-z0-9_]+\.[a-z0-9_]+$')


class VoicePhraseInput(BaseModel):
    intent_id: int = Field(gt=0)
    phrase: str = Field(min_length=1, max_length=255)
    enabled: bool = True

    @field_validator('phrase')
    @classmethod
    def strip_phrase(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Phrase must not be empty')
        return value


class VoicePhraseUpdate(BaseModel):
    phrase: str = Field(min_length=1, max_length=255)
    enabled: bool = True

    @field_validator('phrase')
    @classmethod
    def strip_phrase(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Phrase must not be empty')
        return value


class VoicePhraseModel(BaseModel):
    id: int
    intent_id: int
    phrase: str
    normalized: str
    language: str = 'ru'
    enabled: bool = True
    is_builtin: bool = False
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class VoiceIntentModel(BaseModel):
    id: int
    code: str
    title: str
    description: str | None = None
    priority: int = 50
    enabled: bool = True
    is_builtin: bool = False
    phrases: list[VoicePhraseModel] = Field(default_factory=list)
    steps: list[VoiceStep] = Field(default_factory=list)
    created: datetime | None = None
    updated: datetime | None = None
    model_config = ConfigDict(from_attributes=True)
