from datetime import datetime
from decimal import Decimal
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.models import PortfolioHolding, Stock
from app.db.session import get_db
from app.integrations.kiwoom.client import KiwoomError
from app.prices import PriceService, get_price_service

router = APIRouter()


class StockView(BaseModel):
    symbol: str
    name: str
    market: str
    sector_code: str
    sector_name: str
    group_code: str
    group_name: str
    # Whole won; null until the first daily refresh.
    market_cap: int | None
    market_cap_as_of: datetime | None
    # Villages holding this stock now.
    holders: int


class CandleView(BaseModel):
    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


class ChartView(BaseModel):
    symbol: str
    interval: Literal["minute", "day"]
    as_of: datetime
    candles: list[CandleView]


@router.get("/stocks", response_model=list[StockView], tags=["stocks"])
async def list_stocks(
    q: str | None = Query(None, min_length=1, max_length=50, description="Part of the name, or the start of the code"),
    sector_code: str | None = Query(None, pattern=r"^\d{2}$", description="KRICS level 1, e.g. 50"),
    group_code: str | None = Query(None, pattern=r"^\d{4}$", description="KRICS level 2, e.g. 5030"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, description="Skip this many, for the next page"),
    sort: Literal["market_cap", "popular"] = Query("market_cap", description="popular: most villages holding it first"),
    _: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Stock search and per-sector lists, largest market cap first (or sort=popular). Page with limit and offset."""
    held = (
        select(PortfolioHolding.symbol, func.count().label("holders"))
        .group_by(PortfolioHolding.symbol)
        .subquery()
    )
    holders = func.coalesce(held.c.holders, 0)
    query = select(Stock, holders).outerjoin(held, held.c.symbol == Stock.symbol)
    if q:
        query = query.where(Stock.name.icontains(q, autoescape=True) | Stock.symbol.startswith(q.upper(), autoescape=True))
    if sector_code:
        query = query.where(Stock.sector_code == sector_code)
    if group_code:
        query = query.where(Stock.group_code == group_code)
    order = [Stock.market_cap.desc().nulls_last(), Stock.name, Stock.symbol]
    if sort == "popular":
        order.insert(0, holders.desc())
    rows = await db.execute(query.order_by(*order).offset(offset).limit(limit))
    return [
        StockView(
            symbol=s.symbol, name=s.name, market=s.market,
            sector_code=s.sector_code, sector_name=s.sector.name, group_code=s.group_code, group_name=s.group.name,
            market_cap=s.market_cap, market_cap_as_of=s.market_cap_as_of, holders=count,
        )
        for s, count in rows.unique()
    ]


@router.get("/charts/{symbol}", response_model=ChartView, tags=["prices"])
async def get_chart(
    symbol: str = Path(pattern=r"^[0-9A-Z]{6}$"),
    interval: Literal["minute", "day"] = "minute",
    _: str = Depends(current_user_id),
    prices: PriceService = Depends(get_price_service),
):
    """Candles, oldest first: 1-minute bars (about 2 trading days, refreshed every 30 s) or daily bars
    (about 600 days, every 10 min). Poll this for a live-looking chart."""
    try:
        as_of, candles = await prices.chart(symbol, interval)
    except (KiwoomError, httpx.HTTPError) as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Chart unavailable: {error}")
    return ChartView(symbol=symbol, interval=interval, as_of=as_of, candles=[CandleView(**vars(c)) for c in candles])
