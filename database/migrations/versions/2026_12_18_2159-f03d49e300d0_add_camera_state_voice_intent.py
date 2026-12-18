"""add camera state voice intent

Revision ID: f03d49e300d0
Revises: 4187cc7be4f8
Create Date: 2026-12-18 21:59:00.000000

"""
import re
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f03d49e300d0'
down_revision: Union[str, None] = '4187cc7be4f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LANGUAGE = 'ru'
INTENT_CODE = 'camera.state'

PRESET_INTENT = {
    'code': INTENT_CODE,
    'title': 'Камеры и движение',
    'description': 'Показать камеры зоны, их статус и последние события движения',
    'priority': 72,
    'phrases': (
        'камера', 'камера в', 'камеры', 'камеры в',
        'камеры онлайн', 'какие камеры', 'какие камеры онлайн',
        'какие камеры работают', 'статус камер', 'статус камер в',
        'состояние камер', 'состояние камер в',
        'камера работает', 'камера работает в',
        'камера онлайн', 'камера онлайн в',
        'камера в сети', 'камера в сети в',
        'работает ли камера', 'работает ли камера в',
        'камера включена', 'камера включена в',
        'камеры работают', 'камеры работают в',
        'камеры не работают', 'камеры не работают в',
        'что с камерами', 'что с камерами в',
        'проверь камеры', 'проверь камеры в',
        'показать камеры', 'показать камеры в',
        'камера показывает', 'камера показывает в',
        'видеонаблюдение', 'видеонаблюдение в',
        'движение', 'движение в',
        'есть движение', 'есть движение в',
        'есть ли движение', 'есть ли движение в',
        'было движение', 'было ли движение',
        'было ли движение в', 'было движение в',
        'активность', 'активность в',
        'есть активность', 'есть ли активность',
        'есть ли активность в',
        'есть кто-то', 'есть кто-то в',
        'кто-то есть', 'кто-то есть в',
        'кто в кадре', 'кто в кадре в',
        'что на камере', 'что на камере в',
        'что в кадре', 'что в кадре в',
        'покажи камеру', 'покажи камеру в',
        'последнее событие', 'последнее событие в',
        'последнее движение', 'последнее движение в',
        'события камер', 'события камер в',
    ),
}


def _normalize(text: str) -> str:
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def upgrade() -> None:
    """Upgrade data: add camera state voice intent and phrases."""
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
    """Downgrade data: remove the camera state voice intent."""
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
