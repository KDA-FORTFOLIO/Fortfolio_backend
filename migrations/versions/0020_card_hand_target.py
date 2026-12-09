"""card_hands.target_id: the village a raid hand was dealt for.

Revision ID: 0020_card_hand_target
Revises: 0019_duel_played
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0020_card_hand_target"
down_revision: Union[str, None] = "0019_duel_played"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("card_hands", sa.Column("target_id", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("card_hands", "target_id")
