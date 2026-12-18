"""Merge maintenance mode and extension core permissions heads

Revision ID: 943553c7bffd
Revises: 8c4d6e0f2a31, c6e8a0b2d4f3
Create Date: 2026-12-18

"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = '943553c7bffd'
down_revision: Union[str, None] = ('8c4d6e0f2a31', 'c6e8a0b2d4f3')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
