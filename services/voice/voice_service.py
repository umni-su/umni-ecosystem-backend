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

from models.voice_model import (
    VoiceCommandResponse,
    VoiceInterpretResponse,
    VoiceProviderState,
    VoiceInterpretState,
    VoiceStatusModel,
)
from repositories.presence_repository import PresenceRepository
from repositories.voice_repository import VoiceRepository
from services.presence.presence_service import PresenceService
from services.voice.camera_actions import VoiceCameraService
from services.voice.device_actions import VoiceDeviceService
from services.voice.dictionary_service import VoiceDictionaryService
from services.voice.intent_steps import VoiceStepRunner
from services.voice.normalization import normalize_voice_text
from services.voice.providers import FasterWhisperSTT, PiperTTS, VoiceProviderUnavailable
from services.voice.sensor_actions import VoiceSensorService


SUPPORTED_INTENTS = (
    'voice.help',
    'presence.quiet',
    'presence.observe',
    'presence.summary',
    'device.state',
    'device.on',
    'device.off',
    'sensor.state',
    'camera.state',
)

INTENTS = [
    'presence.summary',
    'presence.quiet',
    'presence.observe',
    'device.state',
    'device.on',
    'device.off',
    'sensor.state',
    'camera.state',
    'voice.help',
    'unknown',
]


class VoiceService:
    """Голосовой API без LLM: детерминированные интенты для «Присутствия».

    Фразы и алиасы зон хранятся в БД (предустановленный словарь + пользовательские).
    Матчинг — по самой длинной совпавшей фразе, при равенстве — по priority интента.
    """

    @staticmethod
    def _resolve_zone_id(text: str, zone_id: int | None, zones: list) -> int | None:
        if zone_id is not None:
            if not any(zone.id == zone_id for zone in zones):
                raise LookupError('Zone not found')
            return zone_id

        normalized = normalize_voice_text(text)
        best_length = 0
        candidates = {}
        for zone in zones:
            labels = [zone.name] + [alias.alias for alias in (zone.aliases or [])]
            for label in labels:
                candidate = normalize_voice_text(label)
                if not candidate or candidate not in normalized:
                    continue
                if len(candidate) > best_length:
                    best_length = len(candidate)
                    candidates = {zone.id: zone}
                elif len(candidate) == best_length:
                    candidates[zone.id] = zone
        if len(candidates) == 1:
            return next(iter(candidates))
        return None

    @staticmethod
    def _mentions_zone(text: str, zones: list) -> bool:
        normalized = normalize_voice_text(text)
        for zone in zones:
            labels = [zone.name] + [alias.alias for alias in (zone.aliases or [])]
            for label in labels:
                candidate = normalize_voice_text(label)
                if candidate and candidate in normalized:
                    return True
        return False

    @staticmethod
    def status() -> VoiceStatusModel:
        stt_ready, stt_error = FasterWhisperSTT.status()
        tts_ready, tts_error = PiperTTS.status()
        return VoiceStatusModel(
            stt=VoiceProviderState(
                available=stt_ready,
                loaded=FasterWhisperSTT.is_loaded(),
                provider=FasterWhisperSTT.name if stt_ready else None,
                detail=stt_error,
            ),
            tts=VoiceProviderState(
                available=tts_ready,
                loaded=PiperTTS.is_loaded(),
                provider=PiperTTS.name if tts_ready else None,
                detail=tts_error,
            ),
            interpretation=VoiceInterpretState(available=True, provider='builtin_rules', intents=INTENTS),
            voice_control={
                'ptt_default': True,
                'wake_word_required': False,
                'raw_audio_retention': False,
                'security_factor': False,
            },
        )

    @classmethod
    def interpret(cls, text: str, zone_id: int | None = None,
                  execute: bool = False) -> VoiceInterpretResponse:
        zones = PresenceRepository.get_zones()
        if zone_id is not None and not any(zone.id == zone_id for zone in zones):
            raise LookupError('Zone not found')

        resolved_zone_id = cls._resolve_zone_id(text, zone_id, zones)
        zone = next((item for item in zones if item.id == resolved_zone_id), None)
        zone_blocked = resolved_zone_id is None and cls._mentions_zone(text, zones)
        intent = VoiceDictionaryService.match(text)

        steps = VoiceRepository.get_intent_steps(intent) if intent else None
        if steps:
            reply, args, executed = VoiceStepRunner.run(steps, zone, zones, execute)
            return VoiceCommandResponse(
                text=text, intent=intent, confidence=0.9,
                zone_id=resolved_zone_id, args=args, reply=reply,
                executed=executed, action='custom',
            )

        if intent not in SUPPORTED_INTENTS:
            intent = None

        if intent == 'voice.help':
            reply = (
                'Пока я умею: «что происходит» или «что на входе» — рассказать о зоне; '
                '«тихий режим» и «обычный режим» — переключить режим зоны; '
                '«включи» и «выключи» с зоной или устройством — управлять устройствами; '
                '«что включено в зале» или «состояние устройств» — показать состояние; '
                '«какая температура в зале» или «сколько градусов» — показать датчики; '
                '«что на камере в зале» или «было ли движение» — показать камеры. '
                'Скажите, например: «Что на входе?»'
            )
            return VoiceInterpretResponse(
                text=text, intent='voice.help', confidence=0.95,
                zone_id=resolved_zone_id, args={}, reply=reply
            )

        if intent in ('presence.quiet', 'presence.observe'):
            mode = 'quiet' if intent == 'presence.quiet' else 'observe'
            if zone is None:
                reply = (
                    'Не понял, какую зону переключить. Назовите зону, например: '
                    '«Тихий режим во входе» или укажите zone_id.'
                )
                return VoiceInterpretResponse(
                    text=text, intent=intent, confidence=0.75,
                    zone_id=None, args={'mode': mode, 'needs_zone': True}, reply=reply
                )
            label = 'тихий' if mode == 'quiet' else 'обычный — наблюдение'
            reply = f'Зона «{zone.name}» переводится в {label} режим.'
            return VoiceInterpretResponse(
                text=text, intent=intent, confidence=0.9,
                zone_id=zone.id, args={'mode': mode}, reply=reply
            )

        if intent == 'camera.state':
            outcome = VoiceCameraService.state(
                text, zone, zones, zone_blocked
            )
            return VoiceInterpretResponse(
                text=text, intent='camera.state', confidence=0.9,
                zone_id=outcome.args.get('zone_id'),
                args=outcome.args, reply=outcome.reply,
            )

        if intent == 'sensor.state':
            outcome = VoiceSensorService.state(
                text, zone, zones, zone_blocked
            )
            return VoiceInterpretResponse(
                text=text, intent='sensor.state', confidence=0.9,
                zone_id=outcome.args.get('zone_id'),
                args=outcome.args, reply=outcome.reply,
            )

        if intent == 'device.state':
            outcome = VoiceDeviceService.state(text, zone, zones, zone_blocked)
            return VoiceInterpretResponse(
                text=text, intent='device.state', confidence=0.9,
                zone_id=outcome.args.get('zone_id'),
                args=outcome.args, reply=outcome.reply,
            )

        if intent in ('device.on', 'device.off'):
            outcome = VoiceDeviceService.set_state(
                text, zone, intent == 'device.on',
                execute=False, zone_blocked=zone_blocked,
            )
            return VoiceInterpretResponse(
                text=text, intent=intent, confidence=0.9,
                zone_id=outcome.args.get('zone_id'),
                args=outcome.args, reply=outcome.reply,
            )

        if intent == 'presence.summary':
            summary_zone_id = zone.id if zone is not None else None
            reply = PresenceService.summary(summary_zone_id)
            return VoiceInterpretResponse(
                text=text, intent='presence.summary', confidence=0.9,
                zone_id=summary_zone_id, args={'zone_id': summary_zone_id}, reply=reply
            )

        reply = (
            'Пока понимаю: «что происходит», «что на входе?», '
            '«тихий режим», «обычный режим», «включи» и «выключи» с зоной или '
            'устройством, «что включено в зале», «какая температура в зале», '
            '«что на камере в зале». Если не получилось — просто нажмите '
            'обычную кнопку или звонок.'
        )
        return VoiceInterpretResponse(
            text=text, intent='unknown', confidence=0.2,
            zone_id=resolved_zone_id, args={}, reply=reply
        )

    @classmethod
    def command(cls, text: str, zone_id: int | None = None) -> VoiceCommandResponse:
        result = cls.interpret(text, zone_id, execute=True)
        if isinstance(result, VoiceCommandResponse):
            return result
        response = VoiceCommandResponse(**result.model_dump())

        if result.intent == 'presence.summary':
            response.action = 'summary'
            return response

        if result.intent in ('device.state', 'sensor.state', 'camera.state'):
            response.action = 'state'
            return response

        if result.intent in ('device.on', 'device.off'):
            zones = PresenceRepository.get_zones()
            zone = next(
                (item for item in zones if item.id == result.zone_id),
                None,
            ) if result.zone_id is not None else None
            zone_blocked = result.zone_id is None and cls._mentions_zone(text, zones)
            outcome = VoiceDeviceService.set_state(
                text, zone, result.intent == 'device.on',
                execute=True, zone_blocked=zone_blocked,
            )
            response.reply = outcome.reply
            response.args = outcome.args
            response.action = outcome.action
            response.executed = outcome.executed
            return response

        if result.intent in ('presence.quiet', 'presence.observe'):
            if result.zone_id is None:
                response.executed = False
                response.action = 'needs_zone'
                return response
            mode = result.args.get('mode')
            try:
                zone = PresenceService.set_mode(result.zone_id, mode)
            except LookupError:
                response.reply = 'Зона не найдена — ничего не меняю.'
                response.action = 'zone_not_found'
                return response
            response.executed = True
            response.action = 'set_mode'
            response.args = {'mode': mode, 'zone_id': zone['id'], 'zone_name': zone['name']}
            response.reply = (
                f'Зона «{zone["name"]}» переведена в '
                f'{"тихий" if mode == "quiet" else "обычный — наблюдение"} режим.'
            )
            return response

        response.action = 'none'
        return response

    @staticmethod
    def transcribe(audio: bytes, filename: str | None = None,
                    content_type: str | None = None) -> tuple[str, str]:
        if not audio:
            raise ValueError('Audio is empty')
        return FasterWhisperSTT.transcribe(audio)

    @staticmethod
    def synthesize(text: str, fmt: str = 'wav') -> tuple[bytes, str]:
        if not text.strip():
            raise ValueError('Text is empty')
        return PiperTTS.synthesize(text, fmt)
