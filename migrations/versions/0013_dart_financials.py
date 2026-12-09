"""DART financials fetched by the server: company codes, yearly key accounts and when each stock was last checked.

Revision ID: 0013_dart_financials
Revises: 0012_tier_icons
"""

from alembic import op
import sqlalchemy as sa

revision = "0013_dart_financials"
down_revision = "0012_tier_icons"
branch_labels = None
depends_on = None

TABLES = ["dart_corps", "financial_years", "financial_checks"]
AMOUNTS = ["revenue", "operating_income", "pretax_income", "net_income", "current_assets", "assets",
           "current_liabilities", "liabilities", "capital_stock", "retained_earnings", "equity"]


def upgrade() -> None:
    op.create_table(
        "dart_corps",
        sa.Column("stock_code", sa.String(6), primary_key=True),
        sa.Column("corp_code", sa.String(8), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "financial_years",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("year", sa.SmallInteger(), primary_key=True),
        sa.Column("statement", sa.String(4), nullable=False),
        *[sa.Column(name, sa.BigInteger(), nullable=True) for name in AMOUNTS],
        sa.Column("report", sa.String(14), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "financial_checks",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest_year", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
    )
    # As on every table: RLS on with no policies, so Supabase's Data API cannot reach it.
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
