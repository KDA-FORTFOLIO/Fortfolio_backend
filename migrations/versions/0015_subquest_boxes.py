"""Sub-quest tasks and boxes, each stock's previous close to pick a box's stock by, and learning mode
without stars (2026-12-09).

quest_progress keeps one row per valley cleared: rows with 0 stars (attacked, never cleared) go, and so does
the stars column. quest_quizzes holds the cards dealt for a valley's card quiz.

market_cap_as_of is cleared so the next hourly market-cap check refreshes at once and fills last_price.

Revision ID: 0015_subquest_boxes
Revises: 0014_remove_etfs
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015_subquest_boxes"
down_revision: Union[str, None] = "0014_remove_etfs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM quest_progress WHERE stars = 0")
    op.drop_column("quest_progress", "stars")
    op.create_table(
        "quest_quizzes",
        sa.Column("owner_id", sa.String(128), primary_key=True),
        sa.Column("quest_code", sa.String(80), primary_key=True),
        sa.Column("card_codes", sa.JSON(), nullable=False),
        sa.Column("answer", sa.String(80), nullable=False),
        sa.Column("dealt_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("stocks", sa.Column("last_price", sa.Numeric(24, 0), nullable=True))
    op.execute("UPDATE stocks SET market_cap_as_of = NULL")
    op.create_table(
        "subquest_boxes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.String(128), nullable=False, index=True),
        sa.Column("stage", sa.Integer(), nullable=False),
        sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", "stage"),
    )
    op.create_table(
        "subquest_tasks",
        sa.Column("owner_id", sa.String(128), primary_key=True),
        sa.Column("code", sa.String(20), primary_key=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("subquest_tasks")
    op.drop_table("subquest_boxes")
    op.drop_column("stocks", "last_price")
    op.drop_table("quest_quizzes")
    op.add_column("quest_progress", sa.Column("stars", sa.Integer(), nullable=False, server_default="3"))
