"""Keep each player's highest confirmed tier.

Revision ID: 0012_tier_icons
Revises: 0011_raid_reservations
"""

from alembic import op
import sqlalchemy as sa

revision = "0012_tier_icons"
down_revision = "0011_raid_reservations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("players", sa.Column("best_tier_rank", sa.Integer(), nullable=False, server_default="0"))
    op.create_check_constraint("ck_players_best_tier_rank", "players", "best_tier_rank BETWEEN 0 AND 5")
    # Older clients could submit any icon key. Bronze is unlocked at rank zero.
    op.execute("""
        UPDATE players SET icon = NULL
        WHERE icon IN ('tier_silver', 'tier_gold', 'tier_platinum', 'tier_diamond', 'tier_master')
    """)


def downgrade() -> None:
    op.drop_constraint("ck_players_best_tier_rank", "players", type_="check")
    op.drop_column("players", "best_tier_rank")
