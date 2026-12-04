import math
import secrets
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import current_user_id
from app.db.models import Attack, AttackCardResult, AttackHoldingSnapshot, Portfolio, PortfolioHolding, Stock
from app.db.models.game import utc_now
from app.db.session import get_db
from app.schemas.game import (
    AttackInput,
    AttackView,
    CardView,
    PortfolioHoldingView,
    PortfolioSyncInput,
    PortfolioView,
    StressTestInput,
    StressTestView,
)
from app.stress.bundle import Bundle, Card, get_bundle
from app.stress.engine import Position, play_card, stress_test

router = APIRouter()


def _portfolio_view(portfolio: Portfolio) -> PortfolioView:
    total = sum((holding.market_value for holding in portfolio.holdings), Decimal("0"))
    holdings = [
        PortfolioHoldingView(
            symbol=item.symbol,
            name=item.name,
            quantity=item.quantity,
            price=item.price,
            asset_group=item.asset_group,
            market_value=item.market_value,
            weight=item.market_value / total if total else Decimal("0"),
        )
        for item in portfolio.holdings
    ]
    return PortfolioView(
        owner_id=portfolio.owner_id,
        synced_at=portfolio.synced_at,
        total_value=total,
        holdings=holdings,
    )


async def _with_sector_and_price(view: PortfolioView, db: AsyncSession, request: Request) -> PortfolioView:
    """Add each holding's KRICS sector and live price, and the village value at those prices."""
    symbols = [item.symbol for item in view.holdings]
    stocks = {}
    if symbols:
        stocks = {stock.symbol: stock for stock in await db.scalars(select(Stock).where(Stock.symbol.in_(symbols)))}
    prices = getattr(request.app.state, "prices", None)
    quotes = (await prices.quotes(symbols))[0] if prices is not None and symbols else {}
    for item in view.holdings:
        stock = stocks.get(item.symbol)
        if stock is not None:
            item.sector_code, item.sector_name, item.sector_slug = stock.sector.code, stock.sector.name, stock.sector.slug
            item.group_code, item.group_name = stock.group.code, stock.group.name
        quote = quotes.get(item.symbol)
        if quote is not None:
            item.current_price, item.price_as_of = quote.price, quote.as_of
            item.current_value = item.quantity * quote.price
    view.current_total_value = sum(
        (item.market_value if item.current_value is None else item.current_value for item in view.holdings),
        Decimal("0"),
    )
    return view


def _card_view(bundle: Bundle, card: Card) -> CardView:
    factors = []
    for factor in bundle.factors:
        shock = card.shock[factor.code]
        factors.append(
            {
                "code": factor.code,
                "name": factor.name,
                "unit": factor.unit,
                "shock": shock,
                "display_change": round(shock if factor.unit == "pp" else math.expm1(shock), 6),
                "direction_label": factor.up_label if shock >= 0 else factor.down_label,
            }
        )
    return CardView(
        **card.model_dump(exclude={"shock"}),
        factors=factors,
        analysis_version=bundle.analysis_version,
    )


def _card_or_404(bundle: Bundle, code: str) -> Card:
    card = bundle.card(code)
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


async def _saved_portfolio(db: AsyncSession, owner_id: str) -> Portfolio | None:
    return await db.scalar(
        select(Portfolio)
        .where(Portfolio.owner_id == owner_id)
        .options(selectinload(Portfolio.holdings))
    )


def _positions(holdings: list[PortfolioHolding], total: Decimal) -> list[Position]:
    return [
        Position(
            symbol=item.symbol,
            name=item.name,
            weight=float(item.market_value / total),
            asset_group=item.asset_group,
        )
        for item in holdings
    ]


def _pct(value: float) -> Decimal:
    return Decimal(str(round(value, 8)))


def _attack_view(attack: Attack, include_holdings: bool = False) -> AttackView:
    results = [
        {
            "card_code": result.card_code,
            "card_name": result.card_name,
            "analysis_version": result.analysis_version,
            "play_order": result.play_order,
            "seed": result.seed,
            "noise_scale": result.noise_scale,
            "weighted_return_pct": result.weighted_return_pct,
            "equal_weight_return_pct": result.equal_weight_return_pct,
            "impact_details": result.impact_details,
        }
        for result in sorted(attack.card_results, key=lambda item: item.play_order)
    ]
    holdings = []
    if include_holdings:
        holdings = [
            PortfolioHoldingView(
                symbol=item.symbol,
                name=item.name,
                quantity=item.quantity,
                price=item.price,
                asset_group=item.asset_group,
                market_value=item.market_value,
                weight=item.weight,
            )
            for item in attack.holdings
        ]
    return AttackView(
        id=attack.id,
        attacker_id=attack.attacker_id,
        defender_id=attack.defender_id,
        attacked_at=attack.attacked_at,
        portfolio_synced_at=attack.portfolio_synced_at,
        base_value=attack.base_value,
        weighted_return_pct=attack.weighted_return_pct,
        equal_weight_return_pct=attack.equal_weight_return_pct,
        card_results=results,
        holdings=holdings,
    )


@router.put("/portfolio/me", response_model=PortfolioView, tags=["portfolio"])
async def save_portfolio(
    payload: PortfolioSyncInput,
    request: Request,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Save the current account composition; Kiwoom sync will call this service path later."""
    symbols = [item.symbol for item in payload.holdings]
    if len(symbols) != len(set(symbols)):
        raise HTTPException(status_code=422, detail="Each symbol may appear only once")

    portfolio = await _saved_portfolio(db, user_id)
    if portfolio is None:
        portfolio = Portfolio(owner_id=user_id)
        db.add(portfolio)
    else:
        portfolio.holdings.clear()
        await db.flush()
        portfolio.synced_at = utc_now()
    for item in payload.holdings:
        portfolio.holdings.append(
            PortfolioHolding(
                symbol=item.symbol,
                name=item.name,
                quantity=item.quantity,
                price=item.price,
                market_value=item.quantity * item.price,
                asset_group=item.asset_group,
            )
        )
    await db.flush()
    await db.refresh(portfolio, attribute_names=["holdings"])
    view = _portfolio_view(portfolio)
    await db.commit()
    return await _with_sector_and_price(view, db, request)


@router.get("/portfolio/me", response_model=PortfolioView, tags=["portfolio"])
async def get_portfolio(
    request: Request,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """The saved village with each building's sector and its value at live prices."""
    portfolio = await _saved_portfolio(db, user_id)
    if portfolio is None:
        raise HTTPException(status_code=404, detail="Saved portfolio not found")
    return await _with_sector_and_price(_portfolio_view(portfolio), db, request)


@router.get("/cards", response_model=list[CardView], tags=["cards"])
async def list_cards(bundle: Bundle = Depends(get_bundle)):
    return [_card_view(bundle, card) for card in bundle.cards]


@router.get("/cards/{card_code}", response_model=CardView, tags=["cards"])
async def get_card(card_code: str, bundle: Bundle = Depends(get_bundle)):
    return _card_view(bundle, _card_or_404(bundle, card_code))


@router.post("/attacks", response_model=AttackView, status_code=201, tags=["attacks"])
async def create_attack(
    payload: AttackInput,
    attacker_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Play one card against the defender's saved portfolio (MVP: one card per attack)."""
    if payload.defender_id == attacker_id:
        raise HTTPException(status_code=422, detail="You cannot attack your own village")
    card = _card_or_404(bundle, payload.card_code)

    portfolio = await _saved_portfolio(db, payload.defender_id)
    if portfolio is None or not portfolio.holdings:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")
    base_value = sum((holding.market_value for holding in portfolio.holdings), Decimal("0"))
    if base_value <= 0:
        raise HTTPException(status_code=409, detail="Target portfolio value must be positive")

    seed = secrets.randbits(63)
    outcome = play_card(bundle, card, _positions(portfolio.holdings, base_value), seed)

    attack = Attack(
        attacker_id=attacker_id,
        defender_id=payload.defender_id,
        portfolio_synced_at=portfolio.synced_at,
        base_value=base_value,
        weighted_return_pct=_pct(outcome["weighted_return_pct"]),
        equal_weight_return_pct=_pct(outcome["equal_weight_return_pct"]),
        holdings=[
            AttackHoldingSnapshot(
                symbol=holding.symbol,
                name=holding.name,
                quantity=holding.quantity,
                price=holding.price,
                market_value=holding.market_value,
                weight=holding.market_value / base_value,
                asset_group=holding.asset_group,
            )
            for holding in portfolio.holdings
        ],
        card_results=[
            AttackCardResult(
                card_code=card.code,
                card_name=card.name,
                analysis_version=bundle.analysis_version,
                play_order=1,
                seed=seed,
                noise_scale=outcome["noise_scale"],
                weighted_return_pct=_pct(outcome["weighted_return_pct"]),
                equal_weight_return_pct=_pct(outcome["equal_weight_return_pct"]),
                impact_details=outcome["impact_details"],
            )
        ],
    )
    db.add(attack)
    await db.commit()

    attack = await db.scalar(
        select(Attack)
        .where(Attack.id == attack.id)
        .options(selectinload(Attack.card_results), selectinload(Attack.holdings))
    )
    return _attack_view(attack)


@router.get("/attacks/{attack_id}", response_model=AttackView, tags=["attacks"])
async def get_attack(
    attack_id: UUID,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    attack = await db.scalar(
        select(Attack)
        .where(Attack.id == attack_id)
        .options(selectinload(Attack.card_results), selectinload(Attack.holdings))
    )
    if attack is None:
        raise HTTPException(status_code=404, detail="Attack not found")
    if user_id not in {attack.attacker_id, attack.defender_id}:
        raise HTTPException(status_code=403, detail="Not allowed to view this attack")
    return _attack_view(attack, include_holdings=user_id == attack.defender_id)


@router.post("/stress-tests/me", response_model=StressTestView, tags=["stress-tests"])
async def stress_test_my_portfolio(
    payload: StressTestInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Serious mode: run one card many times against your own saved portfolio. Nothing is stored."""
    card = _card_or_404(bundle, payload.card_code)
    portfolio = await _saved_portfolio(db, user_id)
    if portfolio is None or not portfolio.holdings:
        raise HTTPException(status_code=404, detail="Saved portfolio not found")
    total = sum((holding.market_value for holding in portfolio.holdings), Decimal("0"))
    if total <= 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Portfolio value must be positive")
    simulations = payload.simulations or bundle.params.serious_simulations
    positions = _positions(portfolio.holdings, total)
    result = await run_in_threadpool(stress_test, bundle, card, positions, simulations)
    return StressTestView(
        card_code=card.code,
        card_name=card.name,
        analysis_version=bundle.analysis_version,
        **result,
    )
