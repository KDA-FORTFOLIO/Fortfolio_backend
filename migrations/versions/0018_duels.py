"""1:1 duels: a duels table, and attacks.duel_id/duel_round so a duel's attacks reuse the attack record.

Revision ID: 0018_duels
Revises: 0017_tier_boxes
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0018_duels"
down_revision: Union[str, None] = "0017_tier_boxes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "duels",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("challenger_id", sa.String(length=16), nullable=False),
        sa.Column("opponent_id", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("challenger_cards", sa.JSON(), nullable=True),
        sa.Column("opponent_cards", sa.JSON(), nullable=True),
        sa.Column("challenger_rematch", sa.Boolean(), nullable=True),
        sa.Column("opponent_rematch", sa.Boolean(), nullable=True),
        sa.Column("winner_id", sa.String(length=16), nullable=True),
        sa.Column("forfeited_by", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_duels_challenger_id", "duels", ["challenger_id"])
    op.create_index("ix_duels_opponent_id", "duels", ["opponent_id"])
    # As on every table: RLS on with no policies, so Supabase's Data API cannot reach it.
    op.execute('ALTER TABLE "duels" ENABLE ROW LEVEL SECURITY')
    op.add_column("attacks", sa.Column("duel_id", sa.Uuid(), nullable=True))
    op.add_column("attacks", sa.Column("duel_round", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_attacks_duel_id", "attacks", "duels", ["duel_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_attacks_duel_id", "attacks", ["duel_id"])


def downgrade() -> None:
    op.drop_index("ix_attacks_duel_id", table_name="attacks")
    op.drop_constraint("fk_attacks_duel_id", "attacks", type_="foreignkey")
    op.drop_column("attacks", "duel_round")
    op.drop_column("attacks", "duel_id")
    op.drop_table("duels")
