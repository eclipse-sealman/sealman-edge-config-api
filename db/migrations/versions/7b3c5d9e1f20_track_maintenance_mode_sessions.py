"""track maintenance mode session start times

Revision ID: 7b3c5d9e1f20
Revises: 6a2b4c8d0e1f
Create Date: 2026-12-18

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7b3c5d9e1f20"
down_revision: Union[str, None] = "6a2b4c8d0e1f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("maintenance_mode_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE devices SET maintenance_mode_started_at = NOW() "
        "WHERE maintenance_mode IS TRUE"
    )


def downgrade() -> None:
    op.drop_column("devices", "maintenance_mode_started_at")
