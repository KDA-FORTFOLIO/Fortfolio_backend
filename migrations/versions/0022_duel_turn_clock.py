"""duels.turn_started_at and turn_count: each duel turn has one minute to play a card, and a missed turn
passes without taking a card, so turns are counted rather than read off the hands (2026-12-10).

Revision ID: 0022_duel_turn_clock
Revises: 0021_drop_duel_played
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0022_duel_turn_clock"
down_revision: Union[str, None] = "0021_drop_duel_played"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("duels", sa.Column("turn_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("duels", sa.Column("turn_count", sa.Integer(), nullable=False, server_default="0"))
    # Duels under way: until now each card played left the 8-card hand.
    op.execute(
        "UPDATE duels SET turn_count = 16 - json_array_length(challenger_cards) - json_array_length(opponent_cards) "
        "WHERE status = 'playing' AND challenger_cards IS NOT NULL AND opponent_cards IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("duels", "turn_count")
    op.drop_column("duels", "turn_started_at")
