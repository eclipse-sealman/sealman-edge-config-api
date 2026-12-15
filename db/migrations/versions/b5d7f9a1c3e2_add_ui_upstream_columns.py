"""add ui upstream columns

Revision ID: b5d7f9a1c3e2
Revises: a4c6e8b0d2f1
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b5d7f9a1c3e2"
down_revision: Union[str, None] = "a4c6e8b0d2f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("extension_upstreams", sa.Column("entry", sa.Text(), nullable=True))
    op.add_column("extension_upstreams", sa.Column("remote_name", sa.Text(), nullable=True))
    op.add_column("extension_upstreams", sa.Column("required_action", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("extension_upstreams", "required_action")
    op.drop_column("extension_upstreams", "remote_name")
    op.drop_column("extension_upstreams", "entry")
