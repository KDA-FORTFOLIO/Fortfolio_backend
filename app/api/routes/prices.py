from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.auth import current_user_id
from app.prices import PriceService, get_price_service

router = APIRouter(tags=["prices"])

MAX_SYMBOLS = 50


class QuoteView(BaseModel):
    symbol: str
    price: Decimal
    change: Decimal | None
    change_rate: Decimal | None
    as_of: datetime
    source: Literal["rest", "realtime"]


class PricesView(BaseModel):
    quotes: list[QuoteView]
    missing: list[str]
    realtime: bool


@router.get("/prices", response_model=PricesView)
async def get_prices(
    symbols: str = Query(description="Comma-separated 6-character codes, e.g. 005930,000660"),
    _: str = Depends(current_user_id),
    prices: PriceService = Depends(get_price_service),
):
    """Current price per symbol (Kiwoom, shared cache). Outside market hours: the last trade."""
    wanted = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    if not wanted or len(wanted) > MAX_SYMBOLS:
        raise HTTPException(status_code=422, detail=f"Give 1 to {MAX_SYMBOLS} symbols")
    found, missing = await prices.quotes(wanted)
    return PricesView(
        quotes=[QuoteView(**vars(found[s])) for s in wanted if s in found],
        missing=missing,
        realtime=prices.feed is not None and prices.feed.live,
    )
