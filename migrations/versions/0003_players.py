"""Players: nickname + 4-digit PIN sign-in.

Revision ID: 0003_players
Revises: 0002_krics_stocks
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_players"
down_revision: Union[str, None] = "0002_krics_stocks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "players",
        sa.Column("nickname", sa.String(length=16), nullable=False),
        sa.Column("pin_hash", sa.String(length=200), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("nickname"),
    )
    op.create_index("ix_players_token_hash", "players", ["token_hash"], unique=True)
    op.execute('ALTER TABLE "players" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_index("ix_players_token_hash", table_name="players")
    op.drop_table("players")
