"""merge main and deployment migration heads

Revision ID: f4a5b6c7d8e9
Revises: c2e4a6b8d0f1, f3a4b5c6d7e8
Create Date: 2026-12-02

"""
from typing import Sequence, Union


revision: str = "f4a5b6c7d8e9"
down_revision: Union[str, Sequence[str], None] = (
    "c2e4a6b8d0f1",
    "f3a4b5c6d7e8",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
