"""Game cash and holdings.

Cash is the sum of cash_ledger rows. The village (portfolios/portfolio_holdings)
is the game portfolio: trades change it, and holding.price is the average buy
price, so market_value is the cost basis.

Anything that spends cash first locks the player's portfolio row, so two
requests from the same player cannot both spend the same balance.
"""

from decimal import ROUND_DOWN, Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import CashEntry, Portfolio, PortfolioHolding


# Korean rules as of 2026: Kiwoom's online (non-face-to-face) commission on both
# sides, and the sell-side securities transaction tax, 0.20% on KOSPI (0.05% + 0.15%
# special rural tax) and KOSDAQ alike. Each is cut to whole won.
FEE_RATE = Decimal("0.00015")
SELL_TAX_RATE = Decimal("0.0020")


def trade_costs(side: str, amount: Decimal) -> tuple[Decimal, Decimal]:
    """(fee, tax) for an order worth amount."""
    fee = (amount * FEE_RATE).quantize(Decimal(1), ROUND_DOWN)
    tax = (amount * SELL_TAX_RATE).quantize(Decimal(1), ROUND_DOWN) if side == "sell" else Decimal(0)
    return fee, tax


async def lock_village(db: AsyncSession, owner_id: str) -> Portfolio:
    """The player's portfolio row, locked for this transaction (created empty if missing)."""
    query = (
        select(Portfolio)
        .where(Portfolio.owner_id == owner_id)
        .options(selectinload(Portfolio.holdings))
        .with_for_update()
    )
    portfolio = await db.scalar(query)
    if portfolio is not None:
        return portfolio
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(Portfolio).values(owner_id=owner_id)
    await db.execute(statement.on_conflict_do_nothing(index_elements=[Portfolio.owner_id]))
    return (await db.scalars(query)).one()


async def cash_balance(db: AsyncSession, owner_id: str) -> Decimal:
    total = await db.scalar(select(func.coalesce(func.sum(CashEntry.amount), 0)).where(CashEntry.owner_id == owner_id))
    return Decimal(total) or Decimal(0)  # Postgres sums to 0E-8; send "0"


async def cash_reasons(db: AsyncSession, owner_id: str) -> set[str]:
    return set(await db.scalars(select(CashEntry.reason).where(CashEntry.owner_id == owner_id).distinct()))


def add_cash(db: AsyncSession, owner_id: str, amount: Decimal, reason: str, ref: str | None = None) -> None:
    db.add(CashEntry(owner_id=owner_id, amount=amount, reason=reason, ref=ref))


async def spend(db: AsyncSession, owner_id: str, amount: Decimal, reason: str, ref: str | None = None) -> None:
    """Take cash out; 409 when the balance is short. Call with the village locked."""
    if await cash_balance(db, owner_id) < amount:
        raise HTTPException(status.HTTP_409_CONFLICT, "Not enough game cash")
    add_cash(db, owner_id, -amount, reason, ref)


def add_shares(portfolio: Portfolio, symbol: str, name: str, quantity: Decimal, price: Decimal) -> None:
    holding = next((item for item in portfolio.holdings if item.symbol == symbol), None)
    if holding is None:
        portfolio.holdings.append(
            PortfolioHolding(
                symbol=symbol, name=name, quantity=quantity, price=price, market_value=quantity * price
            )
        )
        return
    holding.market_value += quantity * price
    holding.quantity += quantity
    holding.price = holding.market_value / holding.quantity


def remove_shares(portfolio: Portfolio, symbol: str, quantity: Decimal, price: Decimal) -> Decimal:
    """Sell from a holding; returns the realized profit against the average buy price."""
    holding = next((item for item in portfolio.holdings if item.symbol == symbol), None)
    if holding is None or holding.quantity < quantity:
        raise HTTPException(status.HTTP_409_CONFLICT, "Not enough shares to sell")
    realized = (price - holding.price) * quantity
    holding.quantity -= quantity
    if holding.quantity == 0:
        portfolio.holdings.remove(holding)
    else:
        holding.market_value = holding.quantity * holding.price
    return realized
