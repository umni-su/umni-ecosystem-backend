"""add onvif settings to camera

Revision ID: c1d2e3f4a5b6
Revises: b7e2d9a4c1f0
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c1d2e3f4a5b6'
down_revision: Union[str, None] = 'b7e2d9a4c1f0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('cameras', sa.Column('onvif', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('cameras', sa.Column('onvif_port', sa.Integer(), nullable=False, server_default='80'))


def downgrade() -> None:
    op.drop_column('cameras', 'onvif_port')
    op.drop_column('cameras', 'onvif')
