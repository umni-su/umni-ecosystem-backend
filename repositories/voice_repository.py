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

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlmodel import col, select

from database.session import read_session, write_session
from entities.voice import VoiceIntentEntity, VoicePhraseEntity
from models.voice_model import (
    VoiceIntentCreate,
    VoiceIntentInput,
    VoiceIntentModel,
    VoicePhraseModel,
    VoiceStep,
)
from services.voice.normalization import VOICE_LANGUAGE, normalize_voice_text


class VoiceRepository:
    @staticmethod
    def _phrase_model(phrase: VoicePhraseEntity) -> VoicePhraseModel:
        return VoicePhraseModel(
            id=phrase.id,
            intent_id=phrase.intent_id,
            phrase=phrase.phrase,
            normalized=phrase.normalized,
            language=phrase.language,
            enabled=phrase.enabled,
            is_builtin=phrase.is_builtin,
            created=phrase.created,
            updated=phrase.updated,
        )

    @classmethod
    def _intent_model(cls, intent: VoiceIntentEntity) -> VoiceIntentModel:
        phrases = sorted(intent.phrases or [], key=lambda item: item.id)
        return VoiceIntentModel(
            id=intent.id,
            code=intent.code,
            title=intent.title,
            description=intent.description,
            priority=intent.priority,
            enabled=intent.enabled,
            is_builtin=intent.is_builtin,
            phrases=[cls._phrase_model(phrase) for phrase in phrases],
            steps=intent.steps or [],
            created=intent.created,
            updated=intent.updated,
        )

    @staticmethod
    def _intent_query():
        return select(VoiceIntentEntity).options(
            selectinload(VoiceIntentEntity.phrases)
        ).order_by(
            col(VoiceIntentEntity.priority).desc(),
            col(VoiceIntentEntity.id).asc(),
        )

    @classmethod
    def list_intents(cls) -> list[VoiceIntentModel]:
        with read_session() as session:
            intents = session.exec(cls._intent_query()).all()
            return [cls._intent_model(intent) for intent in intents]

    @classmethod
    def get_intent(cls, intent_id: int) -> VoiceIntentModel:
        with read_session() as session:
            intent = session.exec(
                cls._intent_query().where(VoiceIntentEntity.id == intent_id)
            ).first()
            if intent is None:
                raise LookupError('Intent not found')
            return cls._intent_model(intent)

    @classmethod
    def set_intent_enabled(cls, intent_id: int, enabled: bool) -> VoiceIntentModel:
        with write_session() as session:
            intent = session.get(VoiceIntentEntity, intent_id)
            if intent is None:
                raise LookupError('Intent not found')
            intent.enabled = enabled
            session.add(intent)
            session.flush()
            session.expire_all()
            intent = session.exec(
                cls._intent_query().where(VoiceIntentEntity.id == intent_id)
            ).first()
            return cls._intent_model(intent)

    @classmethod
    def _get_intent_model(cls, session, intent_id: int) -> VoiceIntentModel:
        session.expire_all()
        intent = session.exec(
            cls._intent_query().where(VoiceIntentEntity.id == intent_id)
        ).first()
        return cls._intent_model(intent)

    @classmethod
    def create_intent(cls, model: VoiceIntentCreate) -> VoiceIntentModel:
        steps = [step.model_dump() for step in model.steps]
        try:
            with write_session() as session:
                intent = VoiceIntentEntity(
                    code=model.code,
                    title=model.title,
                    description=model.description,
                    priority=model.priority,
                    enabled=model.enabled,
                    is_builtin=False,
                    steps=steps,
                )
                session.add(intent)
                session.flush()
                return cls._get_intent_model(session, intent.id)
        except IntegrityError:
            raise ValueError('Intent code already exists')

    @classmethod
    def update_intent(cls, intent_id: int, model: VoiceIntentInput) -> VoiceIntentModel:
        with write_session() as session:
            intent = session.get(VoiceIntentEntity, intent_id)
            if intent is None:
                raise LookupError('Intent not found')
            intent.title = model.title
            intent.description = model.description
            intent.priority = model.priority
            intent.enabled = model.enabled
            intent.steps = [step.model_dump() for step in model.steps]
            session.add(intent)
            session.flush()
            return cls._get_intent_model(session, intent_id)

    @classmethod
    def delete_intent(cls, intent_id: int) -> bool:
        with write_session() as session:
            intent = session.get(VoiceIntentEntity, intent_id)
            if intent is None:
                return False
            if intent.is_builtin:
                raise ValueError('Built-in intent can not be deleted')
            session.delete(intent)
            session.flush()
            return True

    @classmethod
    def get_intent_steps(cls, code: str) -> list[VoiceStep] | None:
        with read_session() as session:
            intent = session.exec(
                select(VoiceIntentEntity).where(VoiceIntentEntity.code == code)
            ).first()
            if intent is None or not intent.steps:
                return None
            return [VoiceStep.model_validate(step) for step in intent.steps]

    @classmethod
    def get_enabled_phrases(cls) -> list[tuple[str, str, int]]:
        with read_session() as session:
            rows = session.exec(
                select(
                    VoicePhraseEntity.normalized,
                    VoiceIntentEntity.code,
                    VoiceIntentEntity.priority,
                )
                .join(VoiceIntentEntity, VoicePhraseEntity.intent_id == VoiceIntentEntity.id)
                .where(
                    VoicePhraseEntity.enabled == True,
                    VoiceIntentEntity.enabled == True,
                    VoicePhraseEntity.language == VOICE_LANGUAGE,
                )
            ).all()
            return [(row[0], row[1], row[2]) for row in rows]

    @staticmethod
    def _phrase_exists(session, language: str, normalized: str,
                       exclude_phrase_id: int | None = None) -> bool:
        query = select(VoicePhraseEntity).where(
            VoicePhraseEntity.language == language,
            VoicePhraseEntity.normalized == normalized,
        )
        if exclude_phrase_id is not None:
            query = query.where(VoicePhraseEntity.id != exclude_phrase_id)
        return session.exec(query).first() is not None

    @classmethod
    def create_phrase(cls, intent_id: int, phrase: str, normalized: str,
                      enabled: bool = True) -> VoicePhraseModel:
        if not normalized:
            raise ValueError('Phrase must contain letters or digits')
        try:
            with write_session() as session:
                if session.get(VoiceIntentEntity, intent_id) is None:
                    raise ValueError('Intent not found')
                if cls._phrase_exists(session, VOICE_LANGUAGE, normalized):
                    raise ValueError('Phrase already exists')
                entity = VoicePhraseEntity(
                    intent_id=intent_id,
                    phrase=phrase,
                    normalized=normalized,
                    language=VOICE_LANGUAGE,
                    enabled=enabled,
                    is_builtin=False,
                )
                session.add(entity)
                session.flush()
                return cls._phrase_model(entity)
        except IntegrityError:
            raise ValueError('Phrase already exists')

    @classmethod
    def update_phrase(cls, phrase_id: int, phrase: str, normalized: str,
                      enabled: bool) -> VoicePhraseModel:
        if not normalized:
            raise ValueError('Phrase must contain letters or digits')
        try:
            with write_session() as session:
                entity = session.get(VoicePhraseEntity, phrase_id)
                if entity is None:
                    raise LookupError('Phrase not found')
                if cls._phrase_exists(session, entity.language, normalized, phrase_id):
                    raise ValueError('Phrase already exists')
                entity.phrase = phrase
                entity.normalized = normalized
                entity.enabled = enabled
                session.add(entity)
                session.flush()
                return cls._phrase_model(entity)
        except IntegrityError:
            raise ValueError('Phrase already exists')

    @classmethod
    def delete_phrase(cls, phrase_id: int) -> bool:
        with write_session() as session:
            entity = session.get(VoicePhraseEntity, phrase_id)
            if entity is None:
                return False
            session.delete(entity)
            session.flush()
            return True

    @classmethod
    def reset_presets(cls, presets) -> list[VoiceIntentModel]:
        with write_session() as session:
            for preset in presets:
                intent = session.exec(
                    select(VoiceIntentEntity).where(VoiceIntentEntity.code == preset['code'])
                ).first()
                if intent is None:
                    intent = VoiceIntentEntity(
                        code=preset['code'],
                        title=preset['title'],
                        description=preset['description'],
                        priority=preset['priority'],
                        enabled=True,
                        is_builtin=True,
                    )
                    session.add(intent)
                    session.flush()
                else:
                    intent.title = preset['title']
                    intent.description = preset['description']
                    intent.priority = preset['priority']
                    intent.enabled = True
                    intent.is_builtin = True
                    session.add(intent)

                for phrase in preset['phrases']:
                    normalized = normalize_voice_text(phrase)
                    if not normalized:
                        continue
                    existing = session.exec(
                        select(VoicePhraseEntity).where(
                            VoicePhraseEntity.language == VOICE_LANGUAGE,
                            VoicePhraseEntity.normalized == normalized,
                        )
                    ).first()
                    if existing is None:
                        session.add(VoicePhraseEntity(
                            intent_id=intent.id,
                            phrase=phrase,
                            normalized=normalized,
                            language=VOICE_LANGUAGE,
                            enabled=True,
                            is_builtin=True,
                        ))
                    elif existing.intent_id == intent.id:
                        existing.phrase = phrase
                        existing.enabled = True
                        existing.is_builtin = True
                        session.add(existing)
                session.flush()
            session.expire_all()
            intents = session.exec(cls._intent_query()).all()
            return [cls._intent_model(intent) for intent in intents]
