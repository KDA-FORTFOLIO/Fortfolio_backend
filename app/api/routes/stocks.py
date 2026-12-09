import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.models import PortfolioHolding, Stock
from app.db.session import get_db
from app.integrations.kiwoom.client import KiwoomError
from app.prices import PriceService, get_price_service
from app.services import financials

log = logging.getLogger(__name__)
router = APIRouter()
PEER_COUNT = 5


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


class FinancialYearView(BaseModel):
    """One business year from the annual report. Amounts in millions of won (백만원); ratios in %."""

    year: int
    statement: str  # 연결 (consolidated) or 별도 (separate, when the company files no consolidated one)
    revenue: int | None
    operating_income: int | None
    pretax_income: int | None
    net_income: int | None
    current_assets: int | None
    assets: int | None
    current_liabilities: int | None
    liabilities: int | None
    capital_stock: int | None
    retained_earnings: int | None
    equity: int | None
    debt_ratio: float | None  # 부채 ÷ 자본; null when equity is zero or negative
    operating_margin: float | None
    net_margin: float | None
    current_ratio: float | None


class IndicatorsView(BaseModel):
    """Kiwoom's figures (ka10001), cached 10 minutes. PER is null for a loss."""

    per: Decimal | None
    pbr: Decimal | None
    eps: Decimal | None
    bps: Decimal | None
    roe: Decimal | None
    market_cap: int | None
    listed_shares: int | None
    float_rate: Decimal | None
    foreign_exhaustion_rate: Decimal | None
    high_250: Decimal | None
    high_250_date: date | None
    low_250: Decimal | None
    low_250_date: date | None
    as_of: datetime


class PeerView(BaseModel):
    """A stock of the same KRICS group, with its latest business year."""

    symbol: str
    name: str
    market_cap: int | None
    latest: FinancialYearView | None


class StockInfoView(StockView):
    unit: Literal["백만원"] = "백만원"
    financials_source: str
    # Oldest first; empty for ETFs and stocks DART has no annual report for.
    financials: list[FinancialYearView]
    # null when Kiwoom is not configured or did not answer
    indicators: IndicatorsView | None
    # Largest market cap first, this stock excluded.
    peers: list[PeerView]


def _year_view(year: financials.FinancialYear) -> FinancialYearView:
    return FinancialYearView(
        **vars(year), debt_ratio=year.debt_ratio, operating_margin=year.operating_margin,
        net_margin=year.net_margin, current_ratio=year.current_ratio,
    )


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


@router.get("/stocks/{symbol}/info", response_model=StockInfoView, tags=["stocks"])
async def stock_info(
    request: Request,
    symbol: str = Path(pattern=r"^[0-9A-Z]{6}$"),
    _: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """One stock's page: yearly financials from DART annual reports (2014-), Kiwoom's PER·PBR·ROE and 250-day range,
    and the largest stocks of the same KRICS group to compare with. When a newer annual report may be out, the
    server first asks DART for it (one call, stored; see app/services/financials.py)."""
    held = select(func.count()).where(PortfolioHolding.symbol == symbol).scalar_subquery()
    row = (await db.execute(select(Stock, held).where(Stock.symbol == symbol))).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Stock not found")
    stock, holders = row

    indicators = None
    prices: PriceService | None = getattr(request.app.state, "prices", None)
    if prices is not None:
        try:
            indicators = IndicatorsView(**vars(await prices.stock_info(symbol)))
        except (KiwoomError, httpx.HTTPError) as error:
            log.warning("stock info for %s unavailable: %s", symbol, error)

    others = await db.scalars(
        select(Stock).where(Stock.group_code == stock.group_code, Stock.symbol != symbol)
        .order_by(Stock.market_cap.desc().nulls_last(), Stock.name).limit(PEER_COUNT)
    )
    others = list(others)
    peer_years = await financials.stored_years(db, [o.symbol for o in others])  # no DART call for peers
    peers = [
        PeerView(symbol=o.symbol, name=o.name, market_cap=o.market_cap,
                 latest=_year_view(peer_years[o.symbol][-1]) if peer_years[o.symbol] else None)
        for o in others
    ]
    years = await financials.financial_years(db, symbol, getattr(request.app.state, "dart", None))

    return StockInfoView(
        symbol=stock.symbol, name=stock.name, market=stock.market,
        sector_code=stock.sector_code, sector_name=stock.sector.name, group_code=stock.group_code, group_name=stock.group.name,
        market_cap=stock.market_cap, market_cap_as_of=stock.market_cap_as_of, holders=holders,
        financials_source=financials.SOURCE,
        financials=[_year_view(year) for year in years],
        indicators=indicators, peers=peers,
    )
