"""Merge field files and base deployment heads

Revision ID: a9c1d3e5f7b8
Revises: a8b0c2d4e6f7, b4c6d8e0f2a3
Create Date: 2026-11-30

"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = 'a9c1d3e5f7b8'
down_revision: Union[str, None] = ('a8b0c2d4e6f7', 'b4c6d8e0f2a3')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
