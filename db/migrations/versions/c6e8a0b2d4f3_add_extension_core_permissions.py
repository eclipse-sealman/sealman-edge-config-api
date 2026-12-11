"""add extension core permissions

Revision ID: c6e8a0b2d4f3
Revises: b5d7f9a1c3e2
Create Date: 2026-12-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c6e8a0b2d4f3"
down_revision: Union[str, None] = "b5d7f9a1c3e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "extensions",
        sa.Column("core_permissions", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.create_index("uq_extensions_internal_key_hash", "extensions", ["internal_key_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_extensions_internal_key_hash", table_name="extensions")
    op.drop_column("extensions", "core_permissions")
