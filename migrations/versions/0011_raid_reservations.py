"""Raid reservations: one attacker holds a village while picking cards.

Revision ID: 0011_raid_reservations
Revises: 0010_friends_icons
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011_raid_reservations"
down_revision: Union[str, None] = "0010_friends_icons"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "raid_reservations",
        sa.Column("defender_id", sa.String(length=128), nullable=False),
        sa.Column("attacker_id", sa.String(length=128), nullable=False),
        sa.Column("reservation_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("defender_id"),
        sa.UniqueConstraint("attacker_id"),
    )
    # As on every table: RLS on with no policies, so Supabase's Data API cannot reach it.
    op.execute('ALTER TABLE "raid_reservations" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_table("raid_reservations")
