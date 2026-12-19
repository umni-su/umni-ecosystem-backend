"""add voice intent steps

Revision ID: 7c3e9a1f5b20
Revises: f03d49e300d0
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7c3e9a1f5b20'
down_revision: Union[str, None] = 'f03d49e300d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('voice_intents', sa.Column('steps', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('voice_intents', 'steps')
