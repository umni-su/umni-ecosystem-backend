"""add rule executions

Revision ID: d9e4b1c2a7f3
Revises: c4b2e1a7f9d0
Create Date: 2026-12-15 22:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


import sqlmodel
# revision identifiers, used by Alembic.
revision: str = 'd9e4b1c2a7f3'
down_revision: Union[str, None] = 'c4b2e1a7f9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'rule_executions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('execution_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('rule_id', sa.Integer(), nullable=False),
        sa.Column('trigger_key', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('entity_type', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('entity_id', sa.Integer(), nullable=True),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('dry_run', sa.Boolean(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('error', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('outcomes', sa.JSON(), nullable=True),
        sa.Column('artifacts', sa.JSON(), nullable=True),
        sa.Column('variables', sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(['rule_id'], ['rules.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rule_executions_execution_id'), 'rule_executions', ['execution_id'], unique=False)
    op.create_index(op.f('ix_rule_executions_rule_id'), 'rule_executions', ['rule_id'], unique=False)
    op.create_index(op.f('ix_rule_executions_trigger_key'), 'rule_executions', ['trigger_key'], unique=False)
    op.create_index(op.f('ix_rule_executions_entity_id'), 'rule_executions', ['entity_id'], unique=False)
    op.create_index(op.f('ix_rule_executions_status'), 'rule_executions', ['status'], unique=False)
    op.create_index(op.f('ix_rule_executions_dry_run'), 'rule_executions', ['dry_run'], unique=False)
    op.create_index(op.f('ix_rule_executions_started_at'), 'rule_executions', ['started_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_rule_executions_started_at'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_dry_run'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_status'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_entity_id'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_trigger_key'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_rule_id'), table_name='rule_executions')
    op.drop_index(op.f('ix_rule_executions_execution_id'), table_name='rule_executions')
    op.drop_table('rule_executions')
