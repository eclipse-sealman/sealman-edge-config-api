"""Merge UI upstream columns and device config states heads

Revision ID: c3d5e7f9a1b4
Revises: b5d7f9a1c3e2, d5e6f7a8b9c0
Create Date: 2026-12-08

"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = 'c3d5e7f9a1b4'
down_revision: Union[str, None] = ('b5d7f9a1c3e2', 'd5e6f7a8b9c0')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
