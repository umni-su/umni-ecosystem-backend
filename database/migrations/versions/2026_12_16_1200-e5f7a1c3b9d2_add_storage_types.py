"""add storage type and options

Revision ID: e5f7a1c3b9d2
Revises: d9e4b1c2a7f3
Create Date: 2026-12-16 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


import sqlmodel
# revision identifiers, used by Alembic.
revision: str = 'e5f7a1c3b9d2'
down_revision: Union[str, None] = 'd9e4b1c2a7f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'storages',
        sa.Column(
            'type',
            sqlmodel.sql.sqltypes.AutoString(),
            nullable=False,
            server_default='local',
        ),
    )
    op.create_index(op.f('ix_storages_type'), 'storages', ['type'], unique=False)
    op.add_column('storages', sa.Column('options', sa.JSON(), nullable=True))
    op.execute(
        "UPDATE storages SET options = json_build_object('path', path) "
        "WHERE type = 'local' AND path IS NOT NULL AND options IS NULL"
    )


def downgrade() -> None:
    op.drop_column('storages', 'options')
    op.drop_index(op.f('ix_storages_type'), table_name='storages')
    op.drop_column('storages', 'type')
