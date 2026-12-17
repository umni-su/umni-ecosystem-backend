"""Remove mqtt.* config values

Revision ID: bb5cc0d46871
Revises: c6cccb1fd411
Create Date: 2026-10-20 09:22:42.473691

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'bb5cc0d46871'
down_revision: Union[str, None] = 'c6cccb1fd411'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Выполняем на соединении Alembic: отдельная сессия не видит таблицы,
    # созданные предыдущими миграциями в ещё не закоммиченной транзакции.
    op.get_bind().execute(sa.text("DELETE FROM configuration WHERE \"key\" ILIKE 'mqtt.%'"))


def downgrade() -> None:
    """Downgrade schema."""
    pass
