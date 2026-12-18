"""add sensor state voice intent

Revision ID: 4187cc7be4f8
Revises: e89748cefda7
Create Date: 2026-12-18 21:44:00.000000

"""
import re
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '4187cc7be4f8'
down_revision: Union[str, None] = 'e89748cefda7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LANGUAGE = 'ru'
INTENT_CODE = 'sensor.state'

PRESET_INTENT = {
    'code': INTENT_CODE,
    'title': 'Показания датчиков',
    'description': 'Показать температуру, влажность и другие датчики',
    'priority': 70,
    'phrases': (
        'какая температура', 'какая температура в',
        'какая температура воздуха', 'какая температура воздуха в',
        'температура', 'температура в',
        'температура воздуха', 'температура воздуха в',
        'покажи температуру', 'скажи температуру',
        'узнай температуру', 'проверь температуру',
        'сколько градусов', 'сколько градусов в',
        'сколько сейчас градусов', 'сколько сейчас градусов в',
        'градусов', 'градусов в',
        'какая влажность', 'какая влажность в', 'влажность',
        'влажность в', 'покажи влажность', 'скажи влажность',
        'проверь влажность', 'сколько влажности', 'уровень влажности',
        'какое давление', 'какое давление в', 'давление',
        'давление в', 'покажи давление',
        'какая освещенность', 'какая освещенность в',
        'освещенность', 'освещенность в', 'освещение в',
        'уровень освещенности', 'сколько люкс',
        'какой co2', 'какой co2 в', 'co2', 'co2 в',
        'уровень co2', 'углекислый газ', 'углекислый газ в',
        'какая батарея', 'заряд батареи', 'уровень заряда',
        'заряд батареи в',
        'показания датчиков', 'показания датчиков в',
        'что с датчиками', 'что с датчиками в',
        'состояние датчиков', 'состояние датчиков в',
        'проверь датчики', 'покажи датчики',
        'какие показания датчиков', 'что показывают датчики',
        'данные датчиков',
        'температура и влажность', 'влажность и температура',
    ),
}


def _normalize(text: str) -> str:
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def upgrade() -> None:
    """Upgrade data: add sensor state voice intent and phrases."""
    conn = op.get_bind()
    now = datetime.now()
    intent = PRESET_INTENT
    intent_id = conn.execute(
        sa.text("SELECT id FROM voice_intents WHERE code = :code"),
        {'code': intent['code']},
    ).scalar_one_or_none()
    if intent_id is None:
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
        normalized = _normalize(phrase)
        exists = conn.execute(
            sa.text(
                "SELECT id FROM voice_phrases "
                "WHERE language = :language AND normalized = :normalized"
            ),
            {'language': LANGUAGE, 'normalized': normalized},
        ).scalar_one_or_none()
        if exists is not None:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO voice_phrases "
                "(intent_id, phrase, normalized, language, enabled, is_builtin, created, updated) "
                "VALUES (:intent_id, :phrase, :normalized, :language, true, true, :now, :now)"
            ),
            {
                'intent_id': intent_id,
                'phrase': phrase,
                'normalized': normalized,
                'language': LANGUAGE,
                'now': now,
            },
        )


def downgrade() -> None:
    """Downgrade data: remove the sensor state voice intent."""
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM voice_phrases WHERE intent_id IN "
            "(SELECT id FROM voice_intents WHERE code = :code)"
        ),
        {'code': INTENT_CODE},
    )
    conn.execute(
        sa.text("DELETE FROM voice_intents WHERE code = :code"),
        {'code': INTENT_CODE},
    )
