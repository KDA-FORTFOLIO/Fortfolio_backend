"""Saved portfolios and immutable attack results.

Cards and model data are not stored here: they ship with the app as the
versioned analysis bundle (app/data/stress_bundle.json).

Row level security is enabled on every table with no policies. The API
connects as the table owner and is unaffected; Supabase's public Data API
(anon/authenticated keys) can read or write nothing.

Revision ID: 0001_portfolios_attacks
Revises:
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_portfolios_attacks"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = [
    "portfolios",
    "portfolio_holdings",
    "attacks",
    "attack_holding_snapshots",
    "attack_card_results",
]


def upgrade() -> None:
    op.create_table(
        "portfolios",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id"),
    )
    op.create_index("ix_portfolios_owner_id", "portfolios", ["owner_id"])

    op.create_table(
        "portfolio_holdings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("portfolio_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("market_value", sa.Numeric(24, 8), nullable=False),
        sa.Column("asset_group", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("portfolio_id", "symbol"),
    )
    op.create_index("ix_portfolio_holdings_portfolio_id", "portfolio_holdings", ["portfolio_id"])
    op.create_index("ix_portfolio_holdings_symbol", "portfolio_holdings", ["symbol"])
    op.create_index("ix_portfolio_holdings_asset_group", "portfolio_holdings", ["asset_group"])

    op.create_table(
        "attacks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attacker_id", sa.String(length=128), nullable=False),
        sa.Column("defender_id", sa.String(length=128), nullable=False),
        sa.Column("attacked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("portfolio_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("base_value", sa.Numeric(24, 8), nullable=False),
        sa.Column("weighted_return_pct", sa.Numeric(12, 8), nullable=False),
        sa.Column("equal_weight_return_pct", sa.Numeric(12, 8), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_attacks_attacker_id", "attacks", ["attacker_id"])
    op.create_index("ix_attacks_defender_id", "attacks", ["defender_id"])

    op.create_table(
        "attack_holding_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attack_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("market_value", sa.Numeric(24, 8), nullable=False),
        sa.Column("weight", sa.Numeric(12, 8), nullable=False),
        sa.Column("asset_group", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(["attack_id"], ["attacks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attack_id", "symbol"),
    )
    op.create_index("ix_attack_holding_snapshots_attack_id", "attack_holding_snapshots", ["attack_id"])

    op.create_table(
        "attack_card_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attack_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("card_code", sa.String(length=80), nullable=False),
        sa.Column("card_name", sa.String(length=120), nullable=False),
        sa.Column("analysis_version", sa.String(length=80), nullable=False),
        sa.Column("play_order", sa.Integer(), nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("noise_scale", sa.Float(), nullable=False),
        sa.Column("weighted_return_pct", sa.Numeric(12, 8), nullable=False),
        sa.Column("equal_weight_return_pct", sa.Numeric(12, 8), nullable=False),
        sa.Column("impact_details", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["attack_id"], ["attacks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attack_id", "play_order"),
    )
    op.create_index("ix_attack_card_results_attack_id", "attack_card_results", ["attack_id"])
    op.create_index("ix_attack_card_results_card_code", "attack_card_results", ["card_code"])

    for table in [*TABLES, "alembic_version"]:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.execute('ALTER TABLE "alembic_version" DISABLE ROW LEVEL SECURITY')
    op.drop_index("ix_attack_card_results_card_code", table_name="attack_card_results")
    op.drop_index("ix_attack_card_results_attack_id", table_name="attack_card_results")
    op.drop_table("attack_card_results")
    op.drop_index("ix_attack_holding_snapshots_attack_id", table_name="attack_holding_snapshots")
    op.drop_table("attack_holding_snapshots")
    op.drop_index("ix_attacks_defender_id", table_name="attacks")
    op.drop_index("ix_attacks_attacker_id", table_name="attacks")
    op.drop_table("attacks")
    op.drop_index("ix_portfolio_holdings_asset_group", table_name="portfolio_holdings")
    op.drop_index("ix_portfolio_holdings_symbol", table_name="portfolio_holdings")
    op.drop_index("ix_portfolio_holdings_portfolio_id", table_name="portfolio_holdings")
    op.drop_table("portfolio_holdings")
    op.drop_index("ix_portfolios_owner_id", table_name="portfolios")
    op.drop_table("portfolios")
