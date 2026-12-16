"""add backup schedules and history

Revision ID: a1b2c3d4e5f6
Revises: e5f7a1c3b9d2
Create Date: 2026-12-16 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = 'e5f7a1c3b9d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'backup_schedules',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('storage_id', sa.Integer(), nullable=False),
        sa.Column('preset', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                  server_default='full'),
        sa.Column('selection', sa.JSON(), nullable=True),
        sa.Column('frequency', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                  server_default='DAY'),
        sa.Column('interval', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('at_time', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('compression_level', sa.Integer(), nullable=False, server_default='3'),
        sa.Column('retention_keep', sa.Integer(), nullable=True),
        sa.Column('retention_days', sa.Integer(), nullable=True),
        sa.Column('created', sa.DateTime(), nullable=False),
        sa.Column('updated', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['storage_id'], ['storages.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_backup_schedules_enabled', 'backup_schedules', ['enabled'])
    op.create_index('ix_backup_schedules_storage_id', 'backup_schedules', ['storage_id'])

    op.create_table(
        'backups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('schedule_id', sa.Integer(), nullable=True),
        sa.Column('storage_id', sa.Integer(), nullable=False),
        sa.Column('trigger', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                  server_default='manual'),
        sa.Column('preset', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                  server_default='full'),
        sa.Column('selection', sa.JSON(), nullable=True),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                  server_default='pending'),
        sa.Column('address', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('size_bytes', sa.BigInteger(), nullable=True),
        sa.Column('checksum_sha256', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('format_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('error', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('stats', sa.JSON(), nullable=True),
        sa.Column('created', sa.DateTime(), nullable=False),
        sa.Column('updated', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['schedule_id'], ['backup_schedules.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['storage_id'], ['storages.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_backups_schedule_id', 'backups', ['schedule_id'])
    op.create_index('ix_backups_storage_id', 'backups', ['storage_id'])
    op.create_index('ix_backups_status', 'backups', ['status'])


def downgrade() -> None:
    op.drop_index('ix_backups_status', table_name='backups')
    op.drop_index('ix_backups_storage_id', table_name='backups')
    op.drop_index('ix_backups_schedule_id', table_name='backups')
    op.drop_table('backups')
    op.drop_index('ix_backup_schedules_storage_id', table_name='backup_schedules')
    op.drop_index('ix_backup_schedules_enabled', table_name='backup_schedules')
    op.drop_table('backup_schedules')
