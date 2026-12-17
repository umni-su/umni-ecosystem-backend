"""Add plugin installation fields

Revision ID: b7c8d9e0f1a2
Revises: a3c4e5f6a7b8
Create Date: 2026-12-17 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7c8d9e0f1a2'
down_revision: Union[str, None] = 'a3c4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('plugins', sa.Column('installed', sa.Boolean(), nullable=False, server_default=sa.text('true')))
    op.add_column('plugins', sa.Column('source', sa.String(), nullable=False, server_default='local'))
    op.add_column('plugins', sa.Column('source_url', sa.String(), nullable=True))
    op.add_column('plugins', sa.Column('api_version', sa.Integer(), nullable=True))
    op.add_column('plugins', sa.Column('requirements_hash', sa.String(), nullable=True))
    op.create_index(op.f('ix_plugins_installed'), 'plugins', ['installed'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_plugins_installed'), table_name='plugins')
    op.drop_column('plugins', 'requirements_hash')
    op.drop_column('plugins', 'api_version')
    op.drop_column('plugins', 'source_url')
    op.drop_column('plugins', 'source')
    op.drop_column('plugins', 'installed')
