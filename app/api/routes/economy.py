from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.models import CashEntry, Order, Stock
from app.db.session import get_db
from app.prices import PriceService, get_price_service
from app.schemas.economy import CashView, OrderInput, OrderResultView, OrderView
from app.services import subquests
from app.services.economy import add_cash, add_shares, cash_balance, lock_village, remove_shares, spend, trade_costs

router = APIRouter()


@router.get("/cash/me", response_model=CashView, tags=["cash"])
async def my_cash(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    entries = await db.scalars(
        select(CashEntry).where(CashEntry.owner_id == user_id).order_by(CashEntry.created_at.desc()).limit(50)
    )
    return CashView(balance=await cash_balance(db, user_id), entries=list(entries))


@router.post("/orders", response_model=OrderResultView, status_code=201, tags=["orders"])
async def place_order(
    payload: OrderInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    prices: PriceService = Depends(get_price_service),
):
    """Buy or sell at the current Kiwoom price, filled at once with game cash.

    Open at any hour: outside market hours the price is the last trade. A buy costs
    amount + fee; a sell pays amount - fee - tax (see trade_costs).
    """
    stock = await db.get(Stock, payload.symbol)
    if stock is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown stock")
    found, _ = await prices.quotes([payload.symbol])
    quote = found.get(payload.symbol)
    if quote is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No current price for this stock")

    quantity = Decimal(payload.quantity)
    amount = quote.price * quantity
    fee, tax = trade_costs(payload.side, amount)
    village = await lock_village(db, user_id)
    order = Order(
        owner_id=user_id, symbol=stock.symbol, name=stock.name, side=payload.side,
        quantity=quantity, price=quote.price, amount=amount, fee=fee, tax=tax,
    )
    db.add(order)
    await db.flush()
    if payload.side == "buy":
        # The buy fee is a cost, not part of the average buy price.
        await spend(db, user_id, amount + fee, "buy", str(order.id))
        add_shares(village, stock.symbol, stock.name, quantity, quote.price)
        await subquests.record_buy(db, prices, user_id, stock)
    else:
        order.realized_pnl = remove_shares(village, stock.symbol, quantity, quote.price) - fee - tax
        add_cash(db, user_id, amount - fee - tax, "sell", str(order.id))
    await db.commit()
    return OrderResultView(order=OrderView.model_validate(order), cash_balance=await cash_balance(db, user_id))


@router.get("/orders/me", response_model=list[OrderView], tags=["orders"])
async def my_orders(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Filled orders, newest first (at most 100). Sells carry the realized profit."""
    orders = await db.scalars(
        select(Order).where(Order.owner_id == user_id).order_by(Order.created_at.desc()).limit(100)
    )
    return list(orders)
