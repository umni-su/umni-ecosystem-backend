"""add camera recording window settings

Revision ID: a3c4e5f6a7b8
Revises: f2a1c3d4e5b6
Create Date: 2026-12-17 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a3c4e5f6a7b8'
down_revision: Union[str, None] = 'f2a1c3d4e5b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('cameras', sa.Column('pre_roll_seconds', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('cameras', sa.Column('post_roll_seconds', sa.Integer(), nullable=False, server_default='5'))
    op.add_column('cameras', sa.Column('detection_interval', sa.Float(), nullable=False, server_default='1.0'))
    op.execute("CREATE INDEX IF NOT EXISTS ix_camera_events_camera_start ON camera_events (camera_id, start)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_camera_events_camera_start")
    op.drop_column('cameras', 'detection_interval')
    op.drop_column('cameras', 'post_roll_seconds')
    op.drop_column('cameras', 'pre_roll_seconds')
