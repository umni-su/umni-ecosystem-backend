"""add voice intents phrases zone aliases

Revision ID: af1418088b81
Revises: 94d72e8877b2
Create Date: 2026-12-18 20:00:06.060302

"""
import re
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import sqlmodel

# revision identifiers, used by Alembic.
revision: str = 'af1418088b81'
down_revision: Union[str, None] = '94d72e8877b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LANGUAGE = 'ru'

PRESET_INTENTS = (
    {
        'code': 'voice.help',
        'title': 'Подсказка',
        'description': 'Что умеет голосовой помощник',
        'priority': 90,
        'phrases': (
            'что ты умеешь', 'что ты можешь', 'помощь', 'команды',
            'что можно спросить', 'справка', 'что умеешь',
        ),
    },
    {
        'code': 'presence.quiet',
        'title': 'Тихий режим',
        'description': 'Перевести зону в режим «тишина»',
        'priority': 80,
        'phrases': (
            'тихий режим', 'режим тишины', 'не беспокоить', 'не мешай',
            'тихо', 'включи тишину', 'перейди в тихий режим',
            'режим не беспокоить', 'сделай тихо',
        ),
    },
    {
        'code': 'presence.observe',
        'title': 'Обычный режим',
        'description': 'Перевести зону в режим наблюдения',
        'priority': 80,
        'phrases': (
            'обычный режим', 'режим наблюдения', 'включи наблюдение',
            'верни наблюдение', 'режим наблюдать', 'выйди из тихого режима',
            'включи обычный режим',
        ),
    },
    {
        'code': 'presence.summary',
        'title': 'Сводка зоны',
        'description': 'Рассказать, что происходит в зоне',
        'priority': 60,
        'phrases': (
            'что происходит', 'что сейчас', 'обстановка',
            'что на входе', 'что у входа', 'кто на входе', 'кто у входа',
            'что там', 'как дела на', 'что в зоне', 'что в комнате',
            'что происходит на', 'что происходит у', 'что сейчас на',
        ),
    },
)


def _normalize(text: str) -> str:
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('voice_intents',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
    sa.Column('title', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
    sa.Column('description', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('priority', sa.Integer(), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('is_builtin', sa.Boolean(), nullable=False),
    sa.Column('created', sa.DateTime(), nullable=False),
    sa.Column('updated', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_voice_intents_code'), 'voice_intents', ['code'], unique=True)
    op.create_index(op.f('ix_voice_intents_enabled'), 'voice_intents', ['enabled'], unique=False)
    op.create_index(op.f('ix_voice_intents_priority'), 'voice_intents', ['priority'], unique=False)
    op.create_table('voice_phrases',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('intent_id', sa.Integer(), nullable=False),
    sa.Column('phrase', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
    sa.Column('normalized', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
    sa.Column('language', sqlmodel.sql.sqltypes.AutoString(length=8), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('is_builtin', sa.Boolean(), nullable=False),
    sa.Column('created', sa.DateTime(), nullable=False),
    sa.Column('updated', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['intent_id'], ['voice_intents.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('language', 'normalized', name='uq_voice_phrase_language_normalized')
    )
    op.create_index(op.f('ix_voice_phrases_enabled'), 'voice_phrases', ['enabled'], unique=False)
    op.create_index(op.f('ix_voice_phrases_intent_id'), 'voice_phrases', ['intent_id'], unique=False)
    op.create_index(op.f('ix_voice_phrases_language'), 'voice_phrases', ['language'], unique=False)
    op.create_index(op.f('ix_voice_phrases_normalized'), 'voice_phrases', ['normalized'], unique=False)
    op.create_table('presence_zone_aliases',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('zone_id', sa.Integer(), nullable=False),
    sa.Column('alias', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
    sa.Column('normalized', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
    sa.Column('is_builtin', sa.Boolean(), nullable=False),
    sa.Column('created', sa.DateTime(), nullable=False),
    sa.Column('updated', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['zone_id'], ['presence_zones.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('zone_id', 'normalized', name='uq_presence_zone_alias')
    )
    op.create_index(op.f('ix_presence_zone_aliases_normalized'), 'presence_zone_aliases', ['normalized'], unique=False)
    op.create_index(op.f('ix_presence_zone_aliases_zone_id'), 'presence_zone_aliases', ['zone_id'], unique=False)

    conn = op.get_bind()
    now = datetime.now()
    for intent in PRESET_INTENTS:
        conn.execute(
            sa.text(
                "INSERT INTO voice_intents "
                "(code, title, description, priority, enabled, is_builtin, created, updated) "
                "VALUES (:code, :title, :description, :priority, true, true, :now, :now)"
            ),
            {
                'code': intent['code'],
                'title': intent['title'],
                'description': intent['description'],
                'priority': intent['priority'],
                'now': now,
            },
        )
        intent_id = conn.execute(
            sa.text("SELECT id FROM voice_intents WHERE code = :code"),
            {'code': intent['code']},
        ).scalar_one()
        for phrase in intent['phrases']:
            conn.execute(
                sa.text(
                    "INSERT INTO voice_phrases "
                    "(intent_id, phrase, normalized, language, enabled, is_builtin, created, updated) "
                    "VALUES (:intent_id, :phrase, :normalized, :language, true, true, :now, :now)"
                ),
                {
                    'intent_id': intent_id,
                    'phrase': phrase,
                    'normalized': _normalize(phrase),
                    'language': LANGUAGE,
                    'now': now,
                },
            )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_presence_zone_aliases_zone_id'), table_name='presence_zone_aliases')
    op.drop_index(op.f('ix_presence_zone_aliases_normalized'), table_name='presence_zone_aliases')
    op.drop_table('presence_zone_aliases')
    op.drop_index(op.f('ix_voice_phrases_normalized'), table_name='voice_phrases')
    op.drop_index(op.f('ix_voice_phrases_language'), table_name='voice_phrases')
    op.drop_index(op.f('ix_voice_phrases_intent_id'), table_name='voice_phrases')
    op.drop_index(op.f('ix_voice_phrases_enabled'), table_name='voice_phrases')
    op.drop_table('voice_phrases')
    op.drop_index(op.f('ix_voice_intents_priority'), table_name='voice_intents')
    op.drop_index(op.f('ix_voice_intents_enabled'), table_name='voice_intents')
    op.drop_index(op.f('ix_voice_intents_code'), table_name='voice_intents')
    op.drop_table('voice_intents')
