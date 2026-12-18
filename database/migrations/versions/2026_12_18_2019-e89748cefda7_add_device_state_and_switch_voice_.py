"""add device state and switch voice intents

Revision ID: e89748cefda7
Revises: af1418088b81
Create Date: 2026-12-18 20:19:07.461595

"""
import re
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e89748cefda7'
down_revision: Union[str, None] = 'af1418088b81'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LANGUAGE = 'ru'
NEW_INTENT_CODES = ('device.on', 'device.off', 'device.state')

PRESET_INTENTS = (
    {
        'code': 'device.on',
        'title': 'Включить устройство',
        'description': 'Включить управляемое устройство через интеграцию',
        'priority': 85,
        'phrases': (
            'включи', 'включить', 'включай', 'вруби', 'врубить', 'врубай',
            'запусти', 'запустить', 'активируй', 'активировать',
            'включи устройство', 'включи прибор', 'включи технику',
            'включи оборудование', 'включи питание', 'включи свет',
            'включи лампу', 'включи освещение', 'включи реле',
            'включи розетку', 'включи вентиляцию', 'включи насос',
            'включи котел', 'подай питание', 'подать питание',
            'дай свет', 'зажги свет', 'подключи', 'подключить',
        ),
    },
    {
        'code': 'device.off',
        'title': 'Выключить устройство',
        'description': 'Выключить управляемое устройство через интеграцию',
        'priority': 85,
        'phrases': (
            'выключи', 'выключить', 'выключай', 'отключи', 'отключить',
            'выруби', 'вырубить', 'вырубай', 'погаси', 'погасить',
            'обесточь', 'обесточить', 'сними питание', 'снять питание',
            'отключи питание', 'выключи питание', 'выключи устройство',
            'выключи прибор', 'выключи технику', 'выключи оборудование',
            'выключи свет', 'выключи лампу', 'выключи освещение',
            'выключи реле', 'выключи розетку', 'выключи вентиляцию',
            'выключи насос', 'выключи котел', 'останови', 'остановить',
            'деактивируй', 'деактивировать',
        ),
    },
    {
        'code': 'device.state',
        'title': 'Состояние устройств',
        'description': 'Показать состояние управляемых устройств',
        'priority': 70,
        'phrases': (
            'состояние', 'статус', 'состояние устройств', 'состояние устройств в',
            'статус устройств', 'статус устройств в', 'состояние техники',
            'состояние оборудования', 'состояние приборов', 'состояние света',
            'состояние реле', 'состояние розетки', 'состояние лампы',
            'состояние насоса', 'проверь состояние', 'проверь статус',
            'проверь устройства', 'покажи состояние', 'покажи статус',
            'покажи устройства', 'покажи что включено', 'покажи что выключено',
            'какое состояние', 'какой статус', 'в каком состоянии',
            'что включено', 'что выключено', 'что сейчас включено',
            'что сейчас выключено', 'что работает', 'что не работает',
            'что включено в', 'что выключено в', 'что работает в',
            'какие включены', 'какие выключены', 'какие устройства включены',
            'какие устройства выключены', 'какие устройства работают',
            'включено ли', 'выключено ли', 'работает ли', 'включен ли',
            'выключен ли', 'что с устройством', 'что с устройствами',
            'что с техникой', 'что с оборудованием', 'что по устройствам',
            'что по свету', 'как работает', 'как работают устройства',
        ),
    },
)


def _normalize(text: str) -> str:
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def upgrade() -> None:
    """Upgrade data: add device state and switch intents."""
    conn = op.get_bind()
    now = datetime.now()
    for intent in PRESET_INTENTS:
        existing = conn.execute(
            sa.text("SELECT id FROM voice_intents WHERE code = :code"),
            {'code': intent['code']},
        ).scalar_one_or_none()
        if existing is None:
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
            existing = conn.execute(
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
                    'intent_id': existing,
                    'phrase': phrase,
                    'normalized': normalized,
                    'language': LANGUAGE,
                    'now': now,
                },
            )


def downgrade() -> None:
    """Downgrade data: remove added voice intents and their phrases."""
    conn = op.get_bind()
    codes = list(NEW_INTENT_CODES)
    params = {f'code_{index}': code for index, code in enumerate(codes)}
    placeholders = ', '.join(f':code_{index}' for index in range(len(codes)))
    conn.execute(
        sa.text(
            f"DELETE FROM voice_phrases WHERE intent_id IN "
            f"(SELECT id FROM voice_intents WHERE code IN ({placeholders}))"
        ),
        params,
    )
    conn.execute(
        sa.text(f"DELETE FROM voice_intents WHERE code IN ({placeholders})"),
        params,
    )
