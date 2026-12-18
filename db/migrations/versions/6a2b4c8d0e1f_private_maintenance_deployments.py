"""mark device-scoped maintenance deployment copies as private

Revision ID: 6a2b4c8d0e1f
Revises: b5d7f9a1c3e2
Create Date: 2026-12-15

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "6a2b4c8d0e1f"
down_revision: Union[str, None] = "b5d7f9a1c3e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "deployments",
        sa.Column("maintenance_device_id", sa.Text(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_deployments_maintenance_device_id",
        "deployments",
        ["maintenance_device_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_deployments_maintenance_device_id",
        "deployments",
        type_="unique",
    )
    op.drop_column("deployments", "maintenance_device_id")
