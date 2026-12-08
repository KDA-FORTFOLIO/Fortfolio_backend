import math
import secrets
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import current_user_id
from app.db.models import (
    Attack, AttackCardResult, AttackHoldingSnapshot, CardHand, Portfolio, PortfolioHolding, PushSubscription, Stock,
)
from app.db.session import get_db
from app.schemas.game import (
    AttackCardResultView,
    AttackInput,
    AttackSummaryView,
    AttackView,
    CardView,
    PortfolioHoldingView,
    PortfolioView,
    StressTestInput,
    TierView,
    VillageSummaryView,
)
from app.services import push, tutorial
from app.services.economy import add_cash, cash_balance, cash_reasons
from app.stress.bundle import Bundle, Card, get_bundle
from app.stress.engine import Position, play_card

router = APIRouter()

# shortcut: provisional PvP rule until the team decides (기획서 7장): a win is village damage
# of 10% or more on the weighted average, paid a flat 50,000.
PVP_WIN_DAMAGE = Decimal("-0.10")
PVP_REWARD = Decimal("50000")
# shortcut: uniform draw from the published cards (the pool already has more weak than strong);
# balance by strength once the team fixes the tier cut-offs.
HAND_SIZE = 6

# shortcut: placeholder thresholds (total assets in won, cash included) until the team picks them.
TIERS = [
    ("bronze", Decimal(0)),
    ("silver", Decimal(2_000_000)),
    ("gold", Decimal(5_000_000)),
    ("platinum", Decimal(10_000_000)),
    ("diamond", Decimal(30_000_000)),
    ("master", Decimal(100_000_000)),
]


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
    symbols = [item.symbol for item in view.holdings if item.symbol != tutorial.STOCK_SYMBOL]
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
        if item.symbol == tutorial.STOCK_SYMBOL:
            item.current_price = tutorial.stock_price(await cash_reasons(db, view.owner_id))
            item.current_value = item.quantity * item.current_price
            continue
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
        sector_impacts=bundle.sector_impacts[card.code],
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
        won=attack.won,
        reward=attack.reward,
        card_results=results,
        holdings=holdings,
    )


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


@router.get("/tier/me", response_model=TierView, tags=["tier"])
async def my_tier(request: Request, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Tier from total assets: cash plus the village at live prices."""
    portfolio = await _saved_portfolio(db, user_id)
    village = Decimal(0)
    if portfolio is not None:
        village = (await _with_sector_and_price(_portfolio_view(portfolio), db, request)).current_total_value
    cash = await cash_balance(db, user_id)
    total = cash + village
    reached = [index for index, (_, floor) in enumerate(TIERS) if total >= floor][-1]
    following = TIERS[reached + 1] if reached + 1 < len(TIERS) else (None, None)
    return TierView(
        cash=cash, village_value=village, total_assets=total,
        tier=TIERS[reached][0], next_tier=following[0], next_tier_at=following[1],
    )


@router.get("/cards", response_model=list[CardView], tags=["cards"])
async def list_cards(bundle: Bundle = Depends(get_bundle)):
    return [_card_view(bundle, card) for card in bundle.cards]


@router.get("/hand/me", response_model=list[CardView], tags=["cards"])
async def my_hand(
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """The cards I may play in my next attack. Kept until an attack uses one, so asking again shows the same cards."""
    hand = await db.get(CardHand, user_id)
    if hand is None or any(bundle.card(code) is None for code in hand.card_codes):  # none yet, or the bundle changed
        codes = secrets.SystemRandom().sample([card.code for card in bundle.cards], min(HAND_SIZE, len(bundle.cards)))
        if hand is None:
            db.add(CardHand(owner_id=user_id, card_codes=codes))
        else:
            hand.card_codes = codes
        try:
            await db.commit()
        except IntegrityError:  # two first requests at once: the other one dealt, show that hand
            await db.rollback()
        hand = await db.get(CardHand, user_id, populate_existing=True)
    return [_card_view(bundle, bundle.card(code)) for code in hand.card_codes]


@router.get("/cards/{card_code}", response_model=CardView, tags=["cards"])
async def get_card(card_code: str, bundle: Bundle = Depends(get_bundle)):
    return _card_view(bundle, _card_or_404(bundle, card_code))


def _composition(holdings) -> dict[str, Decimal]:
    return {item.symbol: item.quantity for item in holdings}


async def _already_paid(db: AsyncSession, attacker_id: str, village: Portfolio) -> bool:
    """True when this attacker's last paid win on this village saw the same buildings (symbol and quantity).

    shortcut: two wins sent at the same moment can both be paid; lock if that gets abused.
    """
    last_paid = await db.scalar(
        select(Attack)
        .where(Attack.attacker_id == attacker_id, Attack.defender_id == village.owner_id, Attack.reward > 0)
        .order_by(Attack.attacked_at.desc())
        .limit(1)
        .options(selectinload(Attack.holdings))
    )
    return last_paid is not None and _composition(last_paid.holdings) == _composition(village.holdings)


@router.post("/stress-test", response_model=AttackCardResultView, tags=["cards"])
async def stress_test(
    payload: StressTestInput,
    _: str = Depends(current_user_id),
    bundle: Bundle = Depends(get_bundle),
):
    """Play one card on any holdings, for practice and the self test. Saves nothing and pays nothing."""
    card = _card_or_404(bundle, payload.card_code)
    total = sum(item.weight for item in payload.holdings)
    positions = [Position(item.symbol, item.name, item.weight / total, item.asset_group) for item in payload.holdings]
    seed = secrets.randbits(63)
    outcome = play_card(bundle, card, positions, seed)
    return AttackCardResultView(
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


@router.post("/attacks", response_model=AttackView, status_code=201, tags=["attacks"])
async def create_attack(
    payload: AttackInput,
    background: BackgroundTasks,
    attacker_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Play one card against the defender's saved portfolio (MVP: one card per attack)."""
    if payload.defender_id == attacker_id:
        raise HTTPException(status_code=422, detail="You cannot attack your own village")
    card = _card_or_404(bundle, payload.card_code)
    # Locked so two attacks sent at once cannot both use the same hand.
    hand = await db.scalar(select(CardHand).where(CardHand.owner_id == attacker_id).with_for_update())
    if hand is None or card.code not in hand.card_codes:
        raise HTTPException(status_code=409, detail="Card is not in your hand; get it from GET /hand/me")

    portfolio = await _saved_portfolio(db, payload.defender_id)
    if portfolio is None or not portfolio.holdings:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")
    base_value = sum((holding.market_value for holding in portfolio.holdings), Decimal("0"))
    if base_value <= 0:
        raise HTTPException(status_code=409, detail="Target portfolio value must be positive")

    seed = secrets.randbits(63)
    outcome = play_card(bundle, card, _positions(portfolio.holdings, base_value), seed)
    won = _pct(outcome["weighted_return_pct"]) <= PVP_WIN_DAMAGE
    paid = won and not await _already_paid(db, attacker_id, portfolio)

    attack = Attack(
        attacker_id=attacker_id,
        defender_id=payload.defender_id,
        portfolio_synced_at=portfolio.synced_at,
        base_value=base_value,
        weighted_return_pct=_pct(outcome["weighted_return_pct"]),
        equal_weight_return_pct=_pct(outcome["equal_weight_return_pct"]),
        won=won,
        reward=PVP_REWARD if paid else Decimal("0"),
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
    await db.delete(hand)  # one attack per hand; GET /hand/me deals the next one
    await db.flush()
    if paid:
        add_cash(db, attacker_id, PVP_REWARD, "attack_reward", str(attack.id))
    await db.commit()

    device = await db.get(PushSubscription, payload.defender_id)
    if device is not None:  # sent after the response, so a slow push service does not hold up the attacker
        background.add_task(
            push.send,
            {"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}},
            {
                "title": "마을이 공격받았어요",
                "body": f"{attacker_id}님이 {card.name} 카드로 공격했어요",
                "attack_id": str(attack.id),
            },
        )

    attack = await db.scalar(
        select(Attack)
        .where(Attack.id == attack.id)
        .options(selectinload(Attack.card_results), selectinload(Attack.holdings))
    )
    return _attack_view(attack)


@router.get("/attacks/received", response_model=list[AttackSummaryView], tags=["attacks"])
async def received_attacks(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Attacks on my village, newest first (at most 50). Open one with GET /attacks/{id}."""
    attacks = await db.scalars(
        select(Attack)
        .where(Attack.defender_id == user_id)
        .options(selectinload(Attack.card_results))
        .order_by(Attack.attacked_at.desc())
        .limit(50)
    )
    return [
        AttackSummaryView(
            id=attack.id,
            attacker_id=attack.attacker_id,
            defender_id=attack.defender_id,
            attacked_at=attack.attacked_at,
            card_code=attack.card_results[0].card_code,
            card_name=attack.card_results[0].card_name,
            weighted_return_pct=attack.weighted_return_pct,
            won=attack.won,
        )
        for attack in attacks
    ]


@router.get("/villages", response_model=list[VillageSummaryView], tags=["villages"])
async def list_villages(
    q: str | None = Query(default=None, min_length=1, max_length=16),
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Up to 20 other villages with at least one building, to pick an opponent.

    Without q: random order. With q: nicknames containing q, exact and shorter matches first.
    """
    query = (
        select(Portfolio.owner_id, func.count(PortfolioHolding.id))
        .join(PortfolioHolding)
        .where(Portfolio.owner_id != user_id)
        .group_by(Portfolio.owner_id)
        .limit(20)
    )
    if q:
        query = query.where(Portfolio.owner_id.icontains(q, autoescape=True)).order_by(
            func.length(Portfolio.owner_id), Portfolio.owner_id
        )
    else:
        query = query.order_by(func.random())
    rows = await db.execute(query)
    return [VillageSummaryView(owner_id=owner_id, buildings=count) for owner_id, count in rows]


@router.get("/villages/{owner_id}", response_model=PortfolioView, tags=["villages"])
async def get_village(
    owner_id: str,
    request: Request,
    _: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Another player's village before attacking: buildings, sectors and live values."""
    portfolio = await _saved_portfolio(db, owner_id)
    if portfolio is None or not portfolio.holdings:
        raise HTTPException(status_code=404, detail="Village not found")
    return await _with_sector_and_price(_portfolio_view(portfolio), db, request)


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
