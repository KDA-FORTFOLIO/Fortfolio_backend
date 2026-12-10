"""Drop duels.played: duel turns now play one card each (2026-12-10), so there is nothing to show ahead.

Revision ID: 0021_drop_duel_played
Revises: 0020_card_hand_target
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0021_drop_duel_played"
down_revision: Union[str, None] = "0020_card_hand_target"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("duels", "played")


def downgrade() -> None:
    op.add_column("duels", sa.Column("played", sa.JSON(), nullable=True))
