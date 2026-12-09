"""duels.played: the cards the player on turn has shown so far, for the other player to watch live.

Revision ID: 0019_duel_played
Revises: 0018_duels
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0019_duel_played"
down_revision: Union[str, None] = "0018_duels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("duels", sa.Column("played", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("duels", "played")
