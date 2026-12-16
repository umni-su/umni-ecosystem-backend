"""add dashboards and dashboard widgets

Revision ID: f2a1c3d4e5b6
Revises: a1b2c3d4e5f6
Create Date: 2026-12-16 15:00:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

revision: str = 'f2a1c3d4e5b6'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


DEFAULT_WIDGETS = [
    {
        'type': 'core.system.metric',
        'title': None,
        'options': {'metric': 'cpu', 'points': 60},
        'x': 0, 'y': 0, 'w': 4, 'h': 3,
    },
    {
        'type': 'core.system.metric',
        'title': None,
        'options': {'metric': 'memory', 'points': 60},
        'x': 4, 'y': 0, 'w': 4, 'h': 3,
    },
    {
        'type': 'core.system.metric',
        'title': None,
        'options': {'metric': 'swap', 'points': 60},
        'x': 8, 'y': 0, 'w': 4, 'h': 3,
    },
    {
        'type': 'core.system.disks',
        'title': None,
        'options': {},
        'x': 0, 'y': 3, 'w': 6, 'h': 3,
    },
    {
        'type': 'core.storage.usage',
        'title': None,
        'options': {},
        'x': 6, 'y': 3, 'w': 6, 'h': 3,
    },
    {
        'type': 'core.logs.feed',
        'title': None,
        'options': {'level': 'ERROR', 'limit': 8},
        'x': 0, 'y': 6, 'w': 8, 'h': 4,
    },
    {
        'type': 'core.backups.status',
        'title': None,
        'options': {'limit': 5},
        'x': 8, 'y': 6, 'w': 4, 'h': 4,
    },
]


def upgrade() -> None:
    op.create_table(
        'dashboards',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('slug', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('description', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('options', sa.JSON(), nullable=True),
        sa.Column('created', sa.DateTime(), nullable=False),
        sa.Column('updated', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_dashboards_name', 'dashboards', ['name'])
    op.create_index('ix_dashboards_slug', 'dashboards', ['slug'], unique=True)
    op.create_index('ix_dashboards_is_default', 'dashboards', ['is_default'])

    op.create_table(
        'dashboard_widgets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('dashboard_id', sa.Integer(), nullable=True),
        sa.Column('type', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('title', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('options', sa.JSON(), nullable=True),
        sa.Column('x', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('y', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('w', sa.Integer(), nullable=False, server_default='4'),
        sa.Column('h', sa.Integer(), nullable=False, server_default='3'),
        sa.Column('visible', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created', sa.DateTime(), nullable=False),
        sa.Column('updated', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['dashboard_id'], ['dashboards.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_dashboard_widgets_dashboard_id', 'dashboard_widgets', ['dashboard_id'])
    op.create_index('ix_dashboard_widgets_type', 'dashboard_widgets', ['type'])

    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO dashboards (name, slug, description, is_default, active, options, created, updated) "
            "VALUES (:name, 'default', :description, true, true, CAST(:options AS json), now(), now())"
        ),
        {
            'name': 'Dashboard',
            'description': 'Default dashboard',
            'options': json.dumps({'columns': 12}),
        },
    )
    dashboard_id = bind.execute(
        sa.text("SELECT id FROM dashboards WHERE slug = 'default'")
    ).scalar()
    for index, item in enumerate(DEFAULT_WIDGETS):
        bind.execute(
            sa.text(
                "INSERT INTO dashboard_widgets "
                "(dashboard_id, type, title, options, x, y, w, h, visible, sort_order, created, updated) "
                "VALUES (:dashboard_id, :type, :title, CAST(:options AS json), :x, :y, :w, :h, true, :sort_order, now(), now())"
            ),
            {
                'dashboard_id': dashboard_id,
                'type': item['type'],
                'title': item['title'],
                'options': json.dumps(item['options']),
                'x': item['x'],
                'y': item['y'],
                'w': item['w'],
                'h': item['h'],
                'sort_order': index,
            },
        )


def downgrade() -> None:
    op.drop_index('ix_dashboard_widgets_type', table_name='dashboard_widgets')
    op.drop_index('ix_dashboard_widgets_dashboard_id', table_name='dashboard_widgets')
    op.drop_table('dashboard_widgets')
    op.drop_index('ix_dashboards_is_default', table_name='dashboards')
    op.drop_index('ix_dashboards_slug', table_name='dashboards')
    op.drop_index('ix_dashboards_name', table_name='dashboards')
    op.drop_table('dashboards')
