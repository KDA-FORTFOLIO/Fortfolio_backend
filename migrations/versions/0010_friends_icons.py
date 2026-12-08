"""Profile icons and friends; row level security on the tables that were missing it.

card_hands (0005), push_subscriptions (0006) and broken_buildings (0008) were created
without it, so Supabase's Data API could reach them. Every table keeps RLS on with no
policies (see 0001).

Revision ID: 0010_friends_icons
Revises: 0009_quest_stars
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0010_friends_icons"
down_revision: Union[str, None] = "0009_quest_stars"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCKED = ("card_hands", "push_subscriptions", "broken_buildings", "friendships")


def upgrade() -> None:
    op.add_column("players", sa.Column("icon", sa.String(length=32), nullable=True))
    op.create_table(
        "friendships",
        sa.Column("player_a", sa.String(length=16), nullable=False),
        sa.Column("player_b", sa.String(length=16), nullable=False),
        sa.Column("requester_id", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("player_a", "player_b"),
    )
    op.create_index("ix_friendships_player_b", "friendships", ["player_b"])
    for table in LOCKED:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    for table in LOCKED[:-1]:
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
    op.drop_table("friendships")
    op.drop_column("players", "icon")
