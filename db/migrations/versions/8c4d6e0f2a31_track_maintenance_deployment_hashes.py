"""track maintenance deployment baseline hashes

Revision ID: 8c4d6e0f2a31
Revises: 7b3c5d9e1f20
Create Date: 2026-12-18

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "8c4d6e0f2a31"
down_revision: Union[str, None] = "7b3c5d9e1f20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("maintenance_mode_baseline_hash", sa.Text(), nullable=True),
    )
    op.execute(
        """
        UPDATE devices AS device
        SET maintenance_mode_baseline_hash = version.content_hash
        FROM deployments AS deployment
        JOIN deployment_versions AS version
          ON version.deployment_id = deployment.id
        WHERE device.maintenance_mode IS TRUE
          AND deployment.maintenance_device_id = device.device_id
        """
    )


def downgrade() -> None:
    op.drop_column("devices", "maintenance_mode_baseline_hash")
