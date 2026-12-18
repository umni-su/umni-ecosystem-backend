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

import re

from models.voice_model import (
    VoiceCommandResponse,
    VoiceInterpretResponse,
    VoiceProviderState,
    VoiceInterpretState,
    VoiceStatusModel,
)
from repositories.presence_repository import PresenceRepository
from services.presence.presence_service import PresenceService
from services.voice.providers import FasterWhisperSTT, PiperTTS, VoiceProviderUnavailable


SUMMARY_PHRASES = (
    'что происходит', 'что сейчас', 'обстановка',
    'что на входе', 'что у входа', 'кто на входе', 'кто у входа',
    'что там', 'как дела на', 'что в зоне', 'что в комнате',
)
QUIET_PHRASES = (
    'тихий режим', 'режим тишины', 'не беспокоить', 'не мешай', 'тихо',
)
OBSERVE_PHRASES = (
    'обычный режим', 'режим наблюдения', 'включи наблюдение',
    'верни наблюдение', 'режим наблюдать',
)
HELP_PHRASES = (
    'что ты умеешь', 'помощь', 'команды', 'что можно спросить',
)

INTENTS = [
    'presence.summary',
    'presence.quiet',
    'presence.observe',
    'voice.help',
    'unknown',
]


class VoiceService:
    """Голосовой API без LLM: детерминированные интенты для «Присутствия».

    STT/TTS подключаются отдельными провайдерами позже; пока API честно
    сообщает, что они недоступны. Текстовые интенты работают уже сейчас.
    """

    @staticmethod
    def _normalize(text: str) -> str:
        text = text.lower().replace('ё', 'е')
        text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
        return re.sub(r'\s+', ' ', text).strip()

    @staticmethod
    def _resolve_zone_id(text: str, zone_id: int | None, zones: list) -> int | None:
        if zone_id is not None:
            if not any(zone.id == zone_id for zone in zones):
                raise LookupError('Zone not found')
            return zone_id

        normalized = VoiceService._normalize(text)
        matches = []
        for zone in zones:
            zone_name = VoiceService._normalize(zone.name)
            if zone_name and zone_name in normalized:
                matches.append(zone)
        matches.sort(key=lambda zone: len(zone.name), reverse=True)
        if len(matches) == 1:
            return matches[0].id
        return None

    @staticmethod
    def status() -> VoiceStatusModel:
        stt_ready, stt_error = FasterWhisperSTT.status()
        tts_ready, tts_error = PiperTTS.status()
        return VoiceStatusModel(
            stt=VoiceProviderState(
                available=stt_ready,
                provider=FasterWhisperSTT.name if stt_ready else None,
                detail=stt_error,
            ),
            tts=VoiceProviderState(
                available=tts_ready,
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
    def interpret(cls, text: str, zone_id: int | None = None) -> VoiceInterpretResponse:
        normalized = cls._normalize(text)
        zones = PresenceRepository.get_zones()
        if zone_id is not None and not any(zone.id == zone_id for zone in zones):
            raise LookupError('Zone not found')

        resolved_zone_id = cls._resolve_zone_id(text, zone_id, zones)
        zone = next((item for item in zones if item.id == resolved_zone_id), None)

        def has_phrase(phrases: tuple) -> bool:
            return any(phrase in normalized for phrase in phrases)

        if has_phrase(HELP_PHRASES):
            reply = (
                'Пока я умею: «что происходит» или «что на входе» — рассказать о зоне; '
                '«тихий режим» и «обычный режим» — переключить режим зоны. '
                'Скажите, например: «Что на входе?»'
            )
            return VoiceInterpretResponse(
                text=text, intent='voice.help', confidence=0.95,
                zone_id=resolved_zone_id, args={}, reply=reply
            )

        if has_phrase(QUIET_PHRASES) or has_phrase(OBSERVE_PHRASES):
            mode = 'quiet' if has_phrase(QUIET_PHRASES) else 'observe'
            intent = 'presence.quiet' if mode == 'quiet' else 'presence.observe'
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

        if has_phrase(SUMMARY_PHRASES) or (zone is not None and 'что' in normalized):
            summary_zone_id = zone.id if zone is not None else None
            reply = PresenceService.summary(summary_zone_id)
            return VoiceInterpretResponse(
                text=text, intent='presence.summary', confidence=0.9,
                zone_id=summary_zone_id, args={'zone_id': summary_zone_id}, reply=reply
            )

        reply = (
            'Пока понимаю: «что происходит», «что на входе?», '
            '«тихий режим», «обычный режим». Если не получилось — просто нажмите '
            'обычную кнопку или звонок.'
        )
        return VoiceInterpretResponse(
            text=text, intent='unknown', confidence=0.2,
            zone_id=resolved_zone_id, args={}, reply=reply
        )

    @classmethod
    def command(cls, text: str, zone_id: int | None = None) -> VoiceCommandResponse:
        result = cls.interpret(text, zone_id)
        response = VoiceCommandResponse(**result.model_dump())

        if result.intent == 'presence.summary':
            response.action = 'summary'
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
