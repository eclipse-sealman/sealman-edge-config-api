"""add device config states (desired / applied device configuration)

Revision ID: d5e6f7a8b9c0
Revises: b8d4f1a6c2e5
Create Date: 2026-12-02

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd5e6f7a8b9c0'
down_revision: Union[str, None] = 'b8d4f1a6c2e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'device_config_states',
        sa.Column('device_id', sa.Text(), nullable=False),
        sa.Column('desired_config', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('current_config', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('apply_status', sa.Text(), server_default='idle', nullable=False),
        sa.Column('apply_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('apply_requested_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('apply_written_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('lease_until', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('last_attempt', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['device_id'], ['devices.device_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('device_id'),
        sa.CheckConstraint("apply_status IN ('idle', 'applying', 'failed')", name='ck_device_config_states_apply_status'),
    )
    op.create_index('ix_device_config_states_apply_status', 'device_config_states', ['apply_status'])


def downgrade() -> None:
    op.drop_index('ix_device_config_states_apply_status', table_name='device_config_states')
    op.drop_table('device_config_states')
