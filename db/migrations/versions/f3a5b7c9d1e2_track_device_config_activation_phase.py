"""track device config activation phase and fixed poll deadline

Revision ID: f3a5b7c9d1e2
Revises: c3d5e7f9a1b4
Create Date: 2026-12-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f3a5b7c9d1e2"
down_revision: Union[str, None] = "c3d5e7f9a1b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("device_config_states", sa.Column("apply_phase", sa.Text(), nullable=True))
    op.add_column("device_config_states", sa.Column("apply_command_status", sa.Text(), nullable=True))
    op.add_column(
        "device_config_states",
        sa.Column("apply_trigger_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("device_config_states", sa.Column("apply_last_seen_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("device_config_states", sa.Column("apply_next_poll_at", sa.TIMESTAMP(timezone=True), nullable=True))

    # Existing activations may already be written to SEMS. Treat them as waiting, but do not
    # invent a countdown deadline; the first subsequent reconcile establishes their phase.
    op.execute(
        "UPDATE device_config_states SET apply_phase = 'waiting' "
        "WHERE apply_status = 'applying' AND apply_written_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("device_config_states", "apply_next_poll_at")
    op.drop_column("device_config_states", "apply_last_seen_at")
    op.drop_column("device_config_states", "apply_trigger_requested")
    op.drop_column("device_config_states", "apply_command_status")
    op.drop_column("device_config_states", "apply_phase")
