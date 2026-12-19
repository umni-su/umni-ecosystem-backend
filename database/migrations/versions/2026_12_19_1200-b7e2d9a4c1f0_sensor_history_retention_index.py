"""sensor history retention index

Revision ID: b7e2d9a4c1f0
Revises: 7c3e9a1f5b20
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b7e2d9a4c1f0'
down_revision: Union[str, None] = '7c3e9a1f5b20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        'ix_device_sensors_history_created',
        'device_sensors_history',
        ['created'],
        unique=False,
    )
    op.drop_index(
        'ix_device_sensors_history_sensor_id',
        table_name='device_sensors_history',
    )


def downgrade() -> None:
    op.create_index(
        'ix_device_sensors_history_sensor_id',
        'device_sensors_history',
        ['sensor_id'],
        unique=False,
    )
    op.drop_index(
        'ix_device_sensors_history_created',
        table_name='device_sensors_history',
    )
