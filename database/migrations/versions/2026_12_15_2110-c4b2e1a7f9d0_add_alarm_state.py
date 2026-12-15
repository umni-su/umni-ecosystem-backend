"""add alarm state

Revision ID: c4b2e1a7f9d0
Revises: 1c2236f713a3
Create Date: 2026-12-15 21:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


import sqlmodel
# revision identifiers, used by Alembic.
revision: str = 'c4b2e1a7f9d0'
down_revision: Union[str, None] = '1c2236f713a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'alarm_state',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('armed', sa.Boolean(), nullable=False),
        sa.Column('triggered', sa.Boolean(), nullable=False),
        sa.Column('triggered_at', sa.DateTime(), nullable=True),
        sa.Column('source_rule_id', sa.Integer(), nullable=True),
        sa.Column('source_execution_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('source_event_id', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('alarm_state')
