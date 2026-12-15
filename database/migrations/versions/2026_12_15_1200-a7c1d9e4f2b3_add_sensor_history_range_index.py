"""add sensor history range index

Revision ID: a7c1d9e4f2b3
Revises: 9bfc718c625d
Create Date: 2026-12-15 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7c1d9e4f2b3'
down_revision: Union[str, None] = '9bfc718c625d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        'ix_device_sensors_history_sensor_created',
        'device_sensors_history',
        ['sensor_id', 'created'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        'ix_device_sensors_history_sensor_created',
        table_name='device_sensors_history',
    )
