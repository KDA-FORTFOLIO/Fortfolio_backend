"""Take ETFs out of the game (2026-12-09).

Every ETF held in a village is refunded at its saved value (quantity x average buy price) as game
cash, reason etf_refund, then the holding and the ETF stock rows go. ETF buildings still shown broken
are dismissed, and progress on the removed valley stage_15 (it held KODEX 200) is dropped. Orders and
attack history keep their ETF rows as history.

Downgrade restores nothing: put the rows back in stock_sector_overrides.csv and run python -m app.krics load.
"""

from alembic import op

revision = "0014_remove_etfs"
down_revision = "0013_dart_financials"
branch_labels = None
depends_on = None

ETFS = "SELECT symbol FROM stocks WHERE market = 'ETF'"


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO cash_ledger (id, owner_id, amount, reason, ref, created_at)
        SELECT gen_random_uuid(), p.owner_id, h.market_value, 'etf_refund', h.symbol, now()
        FROM portfolio_holdings h JOIN portfolios p ON p.id = h.portfolio_id
        WHERE h.symbol IN ({ETFS}) AND h.market_value > 0
        """
    )
    op.execute(f"DELETE FROM portfolio_holdings WHERE symbol IN ({ETFS})")
    op.execute(f"UPDATE broken_buildings SET dismissed_at = now() WHERE dismissed_at IS NULL AND symbol IN ({ETFS})")
    op.execute("DELETE FROM quest_progress WHERE quest_code = 'stage_15'")
    op.execute("DELETE FROM stocks WHERE market = 'ETF'")


def downgrade() -> None:
    pass
