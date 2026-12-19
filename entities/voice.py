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

from typing import Optional

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, Relationship

from entities.mixins.created_updated import TimeStampMixin
from entities.mixins.id_column import IdColumnMixin


class VoiceIntentBase:
    code: str = Field(
        index=True,
        unique=True,
        nullable=False,
        max_length=64
    )
    title: str = Field(
        nullable=False,
        max_length=255
    )
    description: Optional[str] = Field(
        default=None,
        nullable=True
    )
    priority: int = Field(
        default=50,
        index=True,
        nullable=False
    )
    enabled: bool = Field(
        default=True,
        index=True,
        nullable=False
    )
    is_builtin: bool = Field(
        default=False,
        nullable=False
    )
    steps: Optional[list[dict]] = Field(
        default=None,
        sa_column=Column(JSON, nullable=True)
    )


class VoiceIntentEntity(
    TimeStampMixin,
    VoiceIntentBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'voice_intents'

    phrases: list["VoicePhraseEntity"] = Relationship(
        back_populates="intent",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )


class VoicePhraseBase:
    intent_id: int = Field(
        index=True,
        nullable=False,
        foreign_key="voice_intents.id",
        ondelete="CASCADE"
    )
    phrase: str = Field(
        nullable=False,
        max_length=255
    )
    normalized: str = Field(
        index=True,
        nullable=False,
        max_length=255
    )
    language: str = Field(
        default="ru",
        index=True,
        nullable=False,
        max_length=8
    )
    enabled: bool = Field(
        default=True,
        index=True,
        nullable=False
    )
    is_builtin: bool = Field(
        default=False,
        nullable=False
    )


class VoicePhraseEntity(
    TimeStampMixin,
    VoicePhraseBase,
    IdColumnMixin,
    table=True
):
    __tablename__ = 'voice_phrases'
    __table_args__ = (
        UniqueConstraint('language', 'normalized', name='uq_voice_phrase_language_normalized'),
    )

    intent: VoiceIntentEntity | None = Relationship(
        back_populates="phrases"
    )
