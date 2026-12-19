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

import threading
import time

from models.voice_model import (
    VoiceIntentCreate,
    VoiceIntentInput,
    VoiceIntentModel,
    VoicePhraseModel,
)
from repositories.voice_repository import VoiceRepository
from services.voice.dictionary_presets import PRESET_INTENTS
from services.voice.normalization import normalize_voice_text


class VoiceDictionaryService:
    """Словарь интентов и фраз из БД с коротким кэшем в памяти."""

    CACHE_TTL = 30.0
    _cache: list[tuple[str, str, int]] | None = None
    _cache_time = 0.0
    _lock = threading.Lock()

    @classmethod
    def invalidate(cls) -> None:
        with cls._lock:
            cls._cache = None
            cls._cache_time = 0.0

    @classmethod
    def _entries(cls) -> list[tuple[str, str, int]]:
        now = time.monotonic()
        if cls._cache is not None and now - cls._cache_time < cls.CACHE_TTL:
            return cls._cache
        with cls._lock:
            now = time.monotonic()
            if cls._cache is not None and now - cls._cache_time < cls.CACHE_TTL:
                return cls._cache
            entries = VoiceRepository.get_enabled_phrases()
            entries.sort(key=lambda item: (-len(item[0]), -item[2], item[1]))
            cls._cache = entries
            cls._cache_time = time.monotonic()
            return entries

    @classmethod
    def match(cls, text: str) -> str | None:
        normalized = normalize_voice_text(text)
        for phrase, code, _priority in cls._entries():
            if phrase and phrase in normalized:
                return code
        return None

    @staticmethod
    def list_intents() -> list[VoiceIntentModel]:
        return VoiceRepository.list_intents()

    @classmethod
    def set_intent_enabled(cls, intent_id: int, enabled: bool) -> VoiceIntentModel:
        intent = VoiceRepository.set_intent_enabled(intent_id, enabled)
        cls.invalidate()
        return intent

    @classmethod
    def create_intent(cls, model: VoiceIntentCreate) -> VoiceIntentModel:
        return cls._after_mutation(VoiceRepository.create_intent(model))

    @classmethod
    def update_intent(cls, intent_id: int, model: VoiceIntentInput) -> VoiceIntentModel:
        return cls._after_mutation(VoiceRepository.update_intent(intent_id, model))

    @classmethod
    def delete_intent(cls, intent_id: int) -> bool:
        deleted = VoiceRepository.delete_intent(intent_id)
        if deleted:
            cls.invalidate()
        return deleted

    @classmethod
    def add_phrase(cls, intent_id: int, phrase: str, enabled: bool = True) -> VoicePhraseModel:
        return cls._after_mutation(
            VoiceRepository.create_phrase(
                intent_id, phrase, normalize_voice_text(phrase), enabled
            )
        )

    @classmethod
    def update_phrase(cls, phrase_id: int, phrase: str,
                      enabled: bool = True) -> VoicePhraseModel:
        return cls._after_mutation(
            VoiceRepository.update_phrase(
                phrase_id, phrase, normalize_voice_text(phrase), enabled
            )
        )

    @classmethod
    def delete_phrase(cls, phrase_id: int) -> bool:
        deleted = VoiceRepository.delete_phrase(phrase_id)
        if deleted:
            cls.invalidate()
        return deleted

    @classmethod
    def reset_presets(cls) -> list[VoiceIntentModel]:
        intents = VoiceRepository.reset_presets(PRESET_INTENTS)
        cls.invalidate()
        return intents

    @classmethod
    def _after_mutation(cls, result):
        cls.invalidate()
        return result
