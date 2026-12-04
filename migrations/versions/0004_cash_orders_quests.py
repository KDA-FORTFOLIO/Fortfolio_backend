"""Game economy: cash ledger, filled orders (with fee and tax), quest progress,
attack win and reward, and a daily market cap on the stock master.

Revision ID: 0004_cash_orders_quests
Revises: 0003_players
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004_cash_orders_quests"
down_revision: Union[str, None] = "0003_players"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cash_ledger",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("amount", sa.Numeric(24, 8), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("ref", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cash_ledger_owner_id", "cash_ledger", ["owner_id"])
    op.create_index("ix_cash_ledger_reason", "cash_ledger", ["reason"])

    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("amount", sa.Numeric(24, 8), nullable=False),
        sa.Column("fee", sa.Numeric(24, 8), nullable=False),
        sa.Column("tax", sa.Numeric(24, 8), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(24, 8), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_orders_owner_id", "orders", ["owner_id"])

    op.create_table(
        "quest_progress",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("quest_code", sa.String(length=80), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "quest_code"),
    )
    op.create_index("ix_quest_progress_owner_id", "quest_progress", ["owner_id"])

    op.add_column("attacks", sa.Column("won", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("attacks", sa.Column("reward", sa.Numeric(24, 8), nullable=False, server_default="0"))
    op.add_column("stocks", sa.Column("market_cap", sa.Numeric(24, 0), nullable=True))
    op.add_column("stocks", sa.Column("market_cap_as_of", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_stocks_market_cap", "stocks", ["market_cap"])

    for table in ("cash_ledger", "orders", "quest_progress"):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_index("ix_stocks_market_cap", table_name="stocks")
    op.drop_column("stocks", "market_cap_as_of")
    op.drop_column("stocks", "market_cap")
    op.drop_column("attacks", "reward")
    op.drop_column("attacks", "won")
    op.drop_index("ix_quest_progress_owner_id", table_name="quest_progress")
    op.drop_table("quest_progress")
    op.drop_index("ix_orders_owner_id", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_cash_ledger_reason", table_name="cash_ledger")
    op.drop_index("ix_cash_ledger_owner_id", table_name="cash_ledger")
    op.drop_table("cash_ledger")
