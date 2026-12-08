"""add extension_asset_sessions

Revision ID: a4c6e8b0d2f1
Revises: f4a5b6c7d8e9
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision: str = "a4c6e8b0d2f1"
down_revision: Union[str, None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "extension_asset_sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("secret_hash", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("secret_hash", name="uq_extension_asset_sessions_secret_hash"),
    )
    op.create_index("ix_extension_asset_sessions_user_id", "extension_asset_sessions", ["user_id"])
    op.create_index("ix_extension_asset_sessions_expires_at", "extension_asset_sessions", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_extension_asset_sessions_expires_at", table_name="extension_asset_sessions")
    op.drop_index("ix_extension_asset_sessions_user_id", table_name="extension_asset_sessions")
    op.drop_table("extension_asset_sessions")
