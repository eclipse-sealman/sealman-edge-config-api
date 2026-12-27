"""add device discovery

Revision ID: e9a1c3b5d7f4
Revises: 943553c7bffd
Create Date: 2026-12-28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e9a1c3b5d7f4'
down_revision: Union[str, None] = '943553c7bffd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'device_discovery_settings',
        sa.Column('id', sa.SmallInteger(), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('tag_filter_name', sa.Text(), nullable=True),
        sa.Column('tag_filter_value', sa.Text(), nullable=True),
        sa.Column('metadata_map', postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('device_type_id', sa.Text(), server_default='default', nullable=False),
        sa.Column('attempt_limit', sa.Integer(), server_default=sa.text('5'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint('id = 1', name='device_discovery_settings_singleton'),
    )
    op.create_table(
        'discovered_devices',
        sa.Column('device_id', sa.Text(), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('failed_step', sa.Text(), nullable=True),
        sa.Column('error_code', sa.Integer(), nullable=True),
        sa.Column('error_text', sa.Text(), nullable=True),
        sa.Column('first_seen', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_attempt', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('device_id'),
    )


def downgrade() -> None:
    op.drop_table('discovered_devices')
    op.drop_table('device_discovery_settings')
