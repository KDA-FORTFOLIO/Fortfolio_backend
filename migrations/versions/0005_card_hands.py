"""Server-dealt attack hands: the cards a player may play in their next attack.

Revision ID: 0005_card_hands
Revises: 0004_cash_orders_quests
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_card_hands"
down_revision: Union[str, None] = "0004_cash_orders_quests"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "card_hands",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("card_codes", sa.JSON(), nullable=False),
        sa.Column("dealt_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("owner_id"),
    )


def downgrade() -> None:
    op.drop_table("card_hands")
