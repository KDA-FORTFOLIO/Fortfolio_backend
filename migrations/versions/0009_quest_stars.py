"""Learning-mode valleys keep the best stars per player.

Revision ID: 0009_quest_stars
Revises: 0008_attack_stars
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_quest_stars"
down_revision: Union[str, None] = "0008_attack_stars"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("quest_progress", sa.Column("stars", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("quest_progress", "stars")
