import math
import secrets
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import current_user_id
from app.db.models import (
    Attack, AttackCardResult, AttackHoldingSnapshot, BrokenBuilding, CardHand, CashEntry, Order, Player, Portfolio,
    PortfolioHolding, PushSubscription, RaidReservation, Stock,
)
from app.integrations.kiwoom.client import KST
from app.db.session import get_db
from app.schemas.game import (
    AttackCardResultView,
    AttackInput,
    AttackSummaryView,
    AttackView,
    BrokenBuildingView,
    CardView,
    PortfolioHoldingView,
    PortfolioView,
    RaidReservationView,
    RankView,
    StressTestInput,
    TIER_ORDER,
    TierView,
    VillageSummaryView,
)
from app.services import push, tutorial
from app.services.raid_hand import deal_raid_hand
from app.services.economy import (
    FEE_RATE, SELL_TAX_RATE, add_cash, cash_balance, cash_reasons, lock_village, remove_shares, spend, trade_costs,
)
from app.stress.bundle import Bundle, Card, get_bundle
from app.stress.engine import Position, play_card

router = APIRouter()

# PvP (2026-12-08): an attack plays 3 of the 8 dealt cards. Total assets = cash + village at live prices.
# The attacker pays ATTACK_FEE of their total assets; each card that hurts the village more than the
# card's market average is a star, worth STAR_REWARD of the attacker's total assets and 1/STAR_LOSS_DIVISOR of
# the defender's. Each side has a daily cap in stars (KST day); an attacker at the cap attacks for free and
# for nothing, and the defender loses nothing.
ATTACK_CARDS = 3
ATTACK_FEE = Decimal("0.001")  # 0.1 % (2026-12-08)
STAR_REWARD = Decimal("0.01")
STAR_LOSS_DIVISOR = 300  # a star costs 1/300 (1/3 %); divided last so the won amount is exact
DAILY_REWARD_STARS = 30  # 30 % a day
DAILY_LOSS_STARS = 30  # 10 % a day
# A raid hand (GET /hand/me?target=) and a duel hand are dealt for the village they attack: app/services/raid_hand.py.
# Without a target (quests, tutorial) the 8 are a uniform draw from the published cards.
HAND_SIZE = 8
# How long a village stays reserved for one attacker who neither attacks nor releases it (a closed app).
RAID_RESERVATION_TTL = timedelta(minutes=5)
RAID_LOCK_SEED = 72467  # separate this advisory lock from other application locks
TARGET_BUSY = "Target village is busy"  # the app matches on these two texts
RESERVATION_EXPIRED = "Raid reservation expired"

# Floors in total assets (won, cash included) are the brackets Korea Securities Depository uses for how much listed
# stock individual investors hold (2026-12-11, docs/BACKEND_ROADMAP.md): at the end of 2025, 60.5 % held 10M won or
# less, 76.8 % 30M or less, about 92 % 100M or less (end of 2023) and about 0.5 % over 1B.
TIERS = [
    ("bronze", Decimal(0)),
    ("silver", Decimal(10_000_000)),
    ("gold", Decimal(30_000_000)),
    ("platinum", Decimal(100_000_000)),
    ("diamond", Decimal(1_000_000_000)),
]
# The top tier (영웅 in the app) is the top HERO_COUNT players by total assets (2026-12-08), counting only those
# at the diamond floor or above (2026-12-09): with too few rich players there are fewer than 10 heroes.
HERO = "master"
HERO_COUNT = 10
HERO_FLOOR = TIERS[-1][1]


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


async def _village_now(portfolio: Portfolio, db: AsyncSession, request: Request) -> PortfolioView:
    return await _with_sector_and_price(_portfolio_view(portfolio), db, request)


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
            "market_return_pct": result.market_return_pct,
            "star": result.star,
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
        destruction_pct=destruction(attack.weighted_return_pct),
        stars=attack.stars,
        fee=attack.fee,
        reward_stars=attack.reward_stars,
        reward=attack.reward,
        loss_stars=attack.loss_stars,
        loss=attack.loss,
        card_results=results,
        broken_buildings=attack.broken_buildings,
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


async def _ranking(db: AsyncSession, request: Request) -> list[tuple[str, Decimal]]:
    """Every player's total assets (cash + village valued like GET /portfolio/me), highest first, ties by nickname.

    shortcut: values every player on each call, with one batched price request (cached for a minute);
    keep a stored ranking if players ever reach the thousands.
    """
    totals = {nickname: Decimal(0) for nickname in await db.scalars(select(Player.nickname))}
    for owner, amount in await db.execute(select(CashEntry.owner_id, func.sum(CashEntry.amount)).group_by(CashEntry.owner_id)):
        if owner in totals:
            totals[owner] += Decimal(amount)
    rows = [
        row
        for row in await db.execute(
            select(Portfolio.owner_id, PortfolioHolding.symbol, PortfolioHolding.quantity, PortfolioHolding.market_value)
            .join(PortfolioHolding)
        )
        if row.owner_id in totals
    ]
    symbols = sorted({row.symbol for row in rows if row.symbol != tutorial.STOCK_SYMBOL})
    prices = getattr(request.app.state, "prices", None)
    quotes = (await prices.quotes(symbols))[0] if prices is not None and symbols else {}
    rewarded = set(await db.scalars(select(CashEntry.owner_id).where(CashEntry.reason == "tutorial_reward")))
    for owner, symbol, quantity, market_value in rows:
        if symbol == tutorial.STOCK_SYMBOL:
            totals[owner] += quantity * tutorial.stock_price({"tutorial_reward"} if owner in rewarded else set())
        elif symbol in quotes:
            totals[owner] += quantity * quotes[symbol].price
        else:  # no live price: the buy cost, as on the village screen
            totals[owner] += market_value
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


async def _heroes(db: AsyncSession, request: Request) -> list[str]:
    """Nicknames of the heroes, rank order: the top HERO_COUNT players who reach HERO_FLOOR."""
    return [nickname for nickname, total in (await _ranking(db, request))[:HERO_COUNT] if total >= HERO_FLOOR]


async def _record_best_tier(db: AsyncSession, user_id: str, tier: str) -> str:
    rank = TIER_ORDER.index(tier)
    if rank > 0:
        recorded = await db.scalar(
            update(Player)
            .where(Player.nickname == user_id, Player.best_tier_rank < rank)
            .values(best_tier_rank=rank)
            .returning(Player.best_tier_rank)
        )
        if recorded is not None:
            await db.commit()
            return tier
    best = await db.scalar(select(Player.best_tier_rank).where(Player.nickname == user_id))
    return tier if best is None else TIER_ORDER[best]


@router.get("/tier/me", response_model=TierView, tags=["tier"])
async def my_tier(request: Request, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Tier from total assets (cash plus the village at live prices); the top 10 players at diamond or above are heroes."""
    portfolio = await _saved_portfolio(db, user_id)
    village = Decimal(0)
    if portfolio is not None:
        village = (await _village_now(portfolio, db, request)).current_total_value
    cash = await cash_balance(db, user_id)
    total = cash + village
    ladder = [{"tier": name, "floor": floor} for name, floor in TIERS] + [{"tier": HERO, "floor": None}]
    if user_id in await _heroes(db, request):
        current, following = HERO, (None, None)
    else:
        reached = max(index for index, (_, floor) in enumerate(TIERS) if total >= floor)
        current = TIERS[reached][0]
        following = TIERS[reached + 1] if reached + 1 < len(TIERS) else (HERO, None)
    return TierView(
        cash=cash, village_value=village, total_assets=total,
        tier=current, best_tier=await _record_best_tier(db, user_id, current),
        next_tier=following[0], next_tier_at=following[1], ladder=ladder,
    )


@router.get("/tier/top", response_model=list[RankView], tags=["tier"])
async def top_players(request: Request, _: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """The heroes: the top 10 players on the whole server by total assets who reach the diamond floor, so it may hold
    fewer than 10. Rank and nickname only."""
    return [RankView(rank=rank, nickname=nickname) for rank, nickname in enumerate(await _heroes(db, request), start=1)]


@router.get("/cards", response_model=list[CardView], tags=["cards"])
async def list_cards(bundle: Bundle = Depends(get_bundle)):
    return [_card_view(bundle, card) for card in bundle.cards]


@router.get("/hand/me", response_model=list[CardView], tags=["cards"])
async def my_hand(
    target: str | None = Query(None, description="Owner of the village I'm about to raid: deal the hand for it"),
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """The cards I may play in my next attack. Kept until an attack uses one, so asking again shows the same cards.

    With target, the 8 are dealt for that village (app/services/raid_hand.py) and only attack it. Asking with
    another target, or with none, deals again.
    """
    await _lock_raid_attacker(db, user_id)
    hand = await db.get(CardHand, user_id)
    if (
        hand is None
        or hand.target_id != target  # dealt for another village, or a plain hand asked for a raid
        or any(bundle.card(code) is None for code in hand.card_codes)  # the bundle changed
    ):
        codes = deal_cards(bundle) if target is None else await _raid_cards(db, bundle, user_id, target)
        if hand is None:
            db.add(CardHand(owner_id=user_id, card_codes=codes, target_id=target))
        else:
            hand.card_codes = codes
            hand.target_id = target
        try:
            await db.commit()
        except IntegrityError:  # two first requests at once: the other one dealt, show that hand
            await db.rollback()
        hand = await db.get(CardHand, user_id, populate_existing=True)
    return [_card_view(bundle, bundle.card(code)) for code in hand.card_codes]


@router.get("/cards/{card_code}", response_model=CardView, tags=["cards"])
async def get_card(card_code: str, bundle: Bundle = Depends(get_bundle)):
    return _card_view(bundle, _card_or_404(bundle, card_code))


@router.post("/stress-test", response_model=AttackCardResultView, tags=["cards"])
async def stress_test(
    payload: StressTestInput,
    _: str = Depends(current_user_id),
    bundle: Bundle = Depends(get_bundle),
):
    """Play one card on any holdings, for practice and the self test. Saves nothing and pays nothing.

    It also sends the card's market average and the star, as an attack would score them (play_cards), so the
    app draws the same line on a preview card as on the attack's result (2026-12-10; before, it used KOSPI).
    """
    card = _card_or_404(bundle, payload.card_code)
    total = sum(item.weight for item in payload.holdings)
    positions = [Position(item.symbol, item.name, item.weight / total, item.asset_group) for item in payload.holdings]
    seed = secrets.randbits(63)
    outcome = play_card(bundle, card, positions, seed)
    weighted = _pct(outcome["weighted_return_pct"])
    market = _pct(math.expm1(card.market_moves["ALL"]))
    return AttackCardResultView(
        card_code=card.code,
        card_name=card.name,
        analysis_version=bundle.analysis_version,
        play_order=1,
        seed=seed,
        noise_scale=outcome["noise_scale"],
        weighted_return_pct=weighted,
        equal_weight_return_pct=_pct(outcome["equal_weight_return_pct"]),
        impact_details=outcome["impact_details"],
        market_return_pct=market,
        star=weighted < market,
    )


def deal_cards(bundle: Bundle) -> list[str]:
    return secrets.SystemRandom().sample([card.code for card in bundle.cards], min(HAND_SIZE, len(bundle.cards)))


async def _raid_cards(db: AsyncSession, bundle: Bundle, user_id: str, target: str) -> list[str]:
    """A hand dealt for the target's saved village, weighted like the attack's (market value of the holdings)."""
    if target == user_id:
        raise HTTPException(status_code=422, detail="You cannot attack your own village")
    village = await _saved_portfolio(db, target)
    if village is None or not village.holdings:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")
    return deal_for_village(bundle, village)


def deal_for_village(bundle: Bundle, village: Portfolio | None) -> list[str]:
    """8 cards dealt for this village (raids and duels); a plain random hand when it has no value to rank by."""
    total = sum((holding.market_value for holding in village.holdings), Decimal("0")) if village else Decimal("0")
    if total <= 0:
        return deal_cards(bundle)
    return deal_raid_hand(bundle, _positions(village.holdings, total))


def new_attack(
    bundle: Bundle, cards: list[Card], attacker_id: str, village: Portfolio, base_value: Decimal, **fields
) -> Attack:
    """The cards played on the village, with its snapshot and stars; money fields are left to the caller."""
    attack = Attack(
        id=uuid4(),
        attacker_id=attacker_id,
        defender_id=village.owner_id,
        portfolio_synced_at=village.synced_at,
        base_value=base_value,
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
            for holding in village.holdings
        ],
        **fields,
    )
    for result in play_cards(bundle, cards, _positions(village.holdings, base_value)):
        attack.card_results.append(AttackCardResult(**result))
    attack.weighted_return_pct = sum((result.weighted_return_pct for result in attack.card_results), Decimal(0))
    attack.equal_weight_return_pct = sum(
        (result.equal_weight_return_pct for result in attack.card_results), Decimal(0)
    )
    attack.stars = sum(result.star for result in attack.card_results)
    return attack


async def take_hand(db: AsyncSession, bundle: Bundle, owner_id: str, codes: list[str]) -> tuple[CardHand, list[Card]]:
    """The player's hand, locked, and the chosen cards; 404 for an unknown card, 409 for one not in the hand."""
    cards = [_card_or_404(bundle, code) for code in codes]
    # Locked so two attacks sent at once cannot both use the same hand.
    hand = await db.scalar(select(CardHand).where(CardHand.owner_id == owner_id).with_for_update())
    if hand is None or any(card.code not in hand.card_codes for card in cards):
        raise HTTPException(status_code=409, detail="Cards are not in your hand; get it from GET /hand/me")
    return hand, cards


def play_cards(bundle: Bundle, cards: list[Card], positions: list[Position]) -> list[dict]:
    """Each card on the same village; a star when the village falls further than the card's market average."""
    results = []
    for order, card in enumerate(cards, start=1):
        seed = secrets.randbits(63)
        outcome = play_card(bundle, card, positions, seed)
        weighted = _pct(outcome["weighted_return_pct"])
        market = _pct(math.expm1(card.market_moves["ALL"]))
        results.append(
            {
                "card_code": card.code,
                "card_name": card.name,
                "analysis_version": bundle.analysis_version,
                "play_order": order,
                "seed": seed,
                "noise_scale": outcome["noise_scale"],
                "weighted_return_pct": weighted,
                "equal_weight_return_pct": _pct(outcome["equal_weight_return_pct"]),
                "market_return_pct": market,
                "star": weighted < market,
                "impact_details": outcome["impact_details"],
            }
        )
    return results


def destruction(weighted_return_pct: Decimal) -> Decimal:
    return min(Decimal(1), max(Decimal(0), -weighted_return_pct))


def _won(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), ROUND_DOWN)


async def _stars_today(db: AsyncSession, column, who, owner_id: str) -> int:
    """Stars already counted toward this player's daily cap since midnight KST."""
    midnight = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return await db.scalar(
        select(func.coalesce(func.sum(column), 0)).where(who == owner_id, Attack.attacked_at >= midnight)
    )


async def _take_loss(db: AsyncSession, attack: Attack, village: Portfolio, view: PortfolioView) -> Decimal:
    """Take attack.loss from the defender's cash. When cash is short, sell the fewest shares of random
    buildings at the live price (fee and tax as in a normal sell) and mark them broken. Returns what was taken.
    """
    owner_id = village.owner_id
    shortfall = attack.loss - await cash_balance(db, owner_id)
    prices = {
        item.symbol: item.current_price
        for item in view.holdings
        if item.current_price and item.symbol != tutorial.STOCK_SYMBOL  # never sell the tutorial stock away
    }
    symbols = list(prices)
    secrets.SystemRandom().shuffle(symbols)
    for symbol in symbols:
        if shortfall <= 0:
            break
        holding = next(item for item in village.holdings if item.symbol == symbol)
        price = prices[symbol]
        quantity = min(holding.quantity, Decimal(math.ceil(shortfall / (price * (1 - FEE_RATE - SELL_TAX_RATE)))))
        amount = price * quantity
        fee, tax = trade_costs("sell", amount)
        order = Order(
            owner_id=owner_id, symbol=symbol, name=holding.name, side="sell",
            quantity=quantity, price=price, amount=amount, fee=fee, tax=tax,
        )
        order.realized_pnl = remove_shares(village, symbol, quantity, price) - fee - tax
        db.add(order)
        await db.flush()
        add_cash(db, owner_id, amount - fee - tax, "forced_sell", str(order.id))
        db.add(
            BrokenBuilding(
                attack_id=attack.id, owner_id=owner_id, attacker_id=attack.attacker_id, symbol=symbol,
                name=holding.name, quantity=quantity, price=price,
            )
        )
        shortfall -= amount - fee - tax
    taken = min(attack.loss, await cash_balance(db, owner_id))
    if taken > 0:
        add_cash(db, owner_id, -taken, "attack_loss", str(attack.id))
    return taken


async def _live_reservation(db: AsyncSession, defender_id: str) -> RaidReservation | None:
    return await db.scalar(
        select(RaidReservation).where(
            RaidReservation.defender_id == defender_id, RaidReservation.expires_at > datetime.now(timezone.utc)
        )
    )


async def _check_attack_reservation(db: AsyncSession, attacker_id: str, defender_id: str, token: UUID | None) -> None:
    """An attack sends no token to a free village, or the token of my live reservation; anything else is 409.

    Call with the defender's village locked, so no one can reserve it before this transaction ends.
    """
    lease = await _live_reservation(db, defender_id)
    if lease is not None and (lease.attacker_id != attacker_id or token is None):
        raise HTTPException(status_code=409, detail=TARGET_BUSY)
    if token is not None and (lease is None or lease.reservation_id != token):
        raise HTTPException(status_code=409, detail=RESERVATION_EXPIRED)


async def _lock_for_reservation(db: AsyncSession, defender_id: str) -> None:
    """The row lock an attack takes on the defender, so reserve, release and attack on one village run in turn."""
    await db.execute(select(Portfolio.id).where(Portfolio.owner_id == defender_id).with_for_update())


async def _lock_raid_attacker(db: AsyncSession, attacker_id: str) -> None:
    """Order reservations and attacks for this player even when they haven't drawn a hand yet."""
    if db.get_bind().dialect.name == "postgresql":
        key = func.hashtextextended(attacker_id, RAID_LOCK_SEED)
        await db.execute(select(func.pg_advisory_xact_lock(key)))


@router.post(
    "/villages/{owner_id}/raid-reservation", response_model=RaidReservationView, status_code=201, tags=["villages"]
)
async def reserve_raid(
    owner_id: str, attacker_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)
):
    """Hold a village while I pick cards: others cannot reserve or attack it, and matchmaking hides it.

    One reservation per attacker. Reserving again (same or another village) replaces mine with a new token.
    """
    if owner_id == attacker_id:
        raise HTTPException(status_code=422, detail="You cannot attack your own village")
    # Use the same lock order as create_attack before changing any villages.
    await _lock_raid_attacker(db, attacker_id)
    await _lock_for_reservation(db, owner_id)
    portfolio = await _saved_portfolio(db, owner_id)
    if portfolio is None or not portfolio.holdings:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")
    lease = await _live_reservation(db, owner_id)
    if lease is not None and lease.attacker_id != attacker_id:
        raise HTTPException(status_code=409, detail=TARGET_BUSY)

    token = uuid4()
    await db.execute(
        delete(RaidReservation).where(
            or_(RaidReservation.defender_id == owner_id, RaidReservation.attacker_id == attacker_id)
        )
    )
    db.add(
        RaidReservation(
            defender_id=owner_id, attacker_id=attacker_id, reservation_id=token,
            expires_at=datetime.now(timezone.utc) + RAID_RESERVATION_TTL,
        )
    )
    try:
        await db.commit()
    except IntegrityError:  # the uniqueness constraints also protect databases without row locks
        await db.rollback()
        raise HTTPException(status_code=409, detail=TARGET_BUSY)
    return RaidReservationView(reservation_id=token)


@router.delete("/villages/{owner_id}/raid-reservation/{reservation_id}", status_code=204, tags=["villages"])
async def release_raid(
    owner_id: str,
    reservation_id: UUID,
    attacker_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Give the village up. Removes only my own reservation with this token; 204 either way.

    Waits for an attack on this village to finish, so matchmaking does not list it while it is settling.
    """
    await _lock_for_reservation(db, owner_id)
    await db.execute(
        delete(RaidReservation).where(
            RaidReservation.defender_id == owner_id,
            RaidReservation.attacker_id == attacker_id,
            RaidReservation.reservation_id == reservation_id,
        )
    )
    await db.commit()


async def settle_attack(
    db: AsyncSession,
    request: Request,
    bundle: Bundle,
    cards: list[Card],
    villages: dict[str, Portfolio],
    attacker_id: str,
    defender_id: str,
    charge_fee: bool = True,
    **fields,
) -> Attack:
    """Play the cards and move the money (rules at the top of this file). Both villages must be locked.

    charge_fee=False skips the fee: a duel turn plays one card, and only a player's first card of a round pays.
    """
    portfolio = villages[defender_id]
    base_value = sum((holding.market_value for holding in portfolio.holdings), Decimal("0"))
    if not portfolio.holdings or base_value <= 0:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")
    attacker_assets = await cash_balance(db, attacker_id) + (
        await _village_now(villages[attacker_id], db, request)
    ).current_total_value
    defender_view = await _village_now(portfolio, db, request)
    defender_assets = await cash_balance(db, defender_id) + defender_view.current_total_value

    reward_left = DAILY_REWARD_STARS - await _stars_today(db, Attack.reward_stars, Attack.attacker_id, attacker_id)
    paying = reward_left > 0  # at the cap: a free attack that moves no money
    attack = new_attack(
        bundle, cards, attacker_id, portfolio, base_value, **fields,
        fee=_won(attacker_assets * ATTACK_FEE) if paying and charge_fee else Decimal(0),
    )
    if attack.fee > 0:
        await spend(db, attacker_id, attack.fee, "attack_fee", str(attack.id))

    if paying:
        attack.reward_stars = min(attack.stars, reward_left)
        attack.reward = _won(attacker_assets * STAR_REWARD * attack.reward_stars)
        loss_left = DAILY_LOSS_STARS - await _stars_today(
            db, Attack.loss_stars, Attack.defender_id, defender_id
        )
        attack.loss_stars = max(0, min(attack.stars, loss_left))
        attack.loss = _won(defender_assets * attack.loss_stars / STAR_LOSS_DIVISOR)
    db.add(attack)
    await db.flush()
    if attack.reward > 0:
        add_cash(db, attacker_id, attack.reward, "attack_reward", str(attack.id))
    if attack.loss > 0:
        attack.loss = await _take_loss(db, attack, portfolio, defender_view)
    return attack


async def notify(db: AsyncSession, background: BackgroundTasks, owner_id: str, message: dict) -> None:
    """Push to the device the player is signed in on, after the response so a slow push service waits for no one."""
    device = await db.get(PushSubscription, owner_id)
    if device is not None:
        background.add_task(
            push.send, {"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}}, message
        )


@router.post("/attacks", response_model=AttackView, status_code=201, tags=["attacks"])
async def create_attack(
    payload: AttackInput,
    request: Request,
    background: BackgroundTasks,
    attacker_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Play three cards from my hand against the defender's village (rules at the top of this file)."""
    if payload.defender_id == attacker_id:
        raise HTTPException(status_code=422, detail="You cannot attack your own village")
    await _lock_raid_attacker(db, attacker_id)
    hand, cards = await take_hand(db, bundle, attacker_id, payload.card_codes)
    if hand.target_id is not None and hand.target_id != payload.defender_id:
        raise HTTPException(
            status_code=409, detail="This hand was dealt for another village; get it from GET /hand/me?target="
        )
    if await _saved_portfolio(db, payload.defender_id) is None:
        raise HTTPException(status_code=404, detail="Target's saved village was not found")

    # Both villages locked, in name order so A attacking B while B attacks A cannot deadlock.
    villages = {owner: await lock_village(db, owner) for owner in sorted([attacker_id, payload.defender_id])}
    await _check_attack_reservation(db, attacker_id, payload.defender_id, payload.reservation_id)
    attack = await settle_attack(db, request, bundle, cards, villages, attacker_id, payload.defender_id)
    await db.delete(hand)  # one attack per hand; GET /hand/me deals the next one
    # Released with the attack: a failed one rolls back and keeps the reservation.
    await db.execute(
        delete(RaidReservation).where(
            RaidReservation.defender_id == payload.defender_id, RaidReservation.attacker_id == attacker_id
        )
    )
    await db.commit()

    await notify(
        db, background, payload.defender_id,
        {
            "title": "마을이 공격받았어요",
            "body": f"{attacker_id}님이 {', '.join(card.name for card in cards)} 카드로 공격했어요",
            "attack_id": str(attack.id),
        },
    )

    attack = await db.scalar(
        select(Attack)
        .where(Attack.id == attack.id)
        .options(
            selectinload(Attack.card_results), selectinload(Attack.holdings), selectinload(Attack.broken_buildings)
        )
        .execution_options(populate_existing=True)
    )
    return _attack_view(attack)


@router.get("/attacks/received", response_model=list[AttackSummaryView], tags=["attacks"])
async def received_attacks(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Attacks on my village, newest first (at most 50). Open one with GET /attacks/{id}."""
    attacks = await db.scalars(
        select(Attack)
        .where(Attack.defender_id == user_id, Attack.duel_id.is_(None))  # duel attacks show in the duel
        .options(selectinload(Attack.card_results))
        .order_by(Attack.attacked_at.desc())
        .limit(50)
    )
    attacks = list(attacks)
    attackers = {attack.attacker_id for attack in attacks}
    icons = dict((await db.execute(select(Player.nickname, Player.icon).where(Player.nickname.in_(attackers)))).all())
    return [
        AttackSummaryView(
            id=attack.id,
            attacker_id=attack.attacker_id,
            attacker_icon=icons.get(attack.attacker_id),
            defender_id=attack.defender_id,
            attacked_at=attack.attacked_at,
            card_codes=[result.card_code for result in attack.card_results],
            card_names=[result.card_name for result in attack.card_results],
            weighted_return_pct=attack.weighted_return_pct,
            destruction_pct=destruction(attack.weighted_return_pct),
            stars=attack.stars,
            loss=attack.loss,
            reward_stars=attack.reward_stars,
            loss_stars=attack.loss_stars,
        )
        for attack in attacks
    ]


@router.get("/broken-buildings/me", response_model=list[BrokenBuildingView], tags=["attacks"])
async def my_broken_buildings(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Buildings sold off my village by attacks that I have not dismissed yet, newest first."""
    return list(
        await db.scalars(
            select(BrokenBuilding)
            .where(BrokenBuilding.owner_id == user_id, BrokenBuilding.dismissed_at.is_(None))
            .order_by(BrokenBuilding.created_at.desc())
        )
    )


@router.post("/broken-buildings/{building_id}/dismiss", status_code=204, tags=["attacks"])
async def dismiss_broken_building(
    building_id: UUID, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)
):
    """The owner has seen it (closed it or pressed revenge): stop showing it."""
    building = await db.get(BrokenBuilding, building_id)
    if building is None or building.owner_id != user_id:
        raise HTTPException(status_code=404, detail="Broken building not found")
    if building.dismissed_at is None:
        building.dismissed_at = datetime.now(timezone.utc)
        await db.commit()


@router.get("/villages", response_model=list[VillageSummaryView], tags=["villages"])
async def list_villages(
    q: str | None = Query(default=None, min_length=1, max_length=16),
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Up to 20 other villages with at least one building, to pick an opponent.

    Villages another attacker has reserved or whose balances are being updated are left out.
    Without q: random order. With q: nicknames containing q, exact and shorter matches first.
    """
    busy = select(RaidReservation.defender_id).where(
        RaidReservation.attacker_id != user_id, RaidReservation.expires_at > datetime.now(timezone.utc)
    )
    building_count = (
        select(func.count(PortfolioHolding.id))
        .where(PortfolioHolding.portfolio_id == Portfolio.id)
        .correlate(Portfolio)
        .scalar_subquery()
    )
    query = select(Portfolio.owner_id, building_count).where(
        Portfolio.owner_id != user_id, Portfolio.owner_id.not_in(busy), Portfolio.holdings.any()
    ).limit(20)
    if q:
        query = query.where(Portfolio.owner_id.icontains(q, autoescape=True)).order_by(
            func.length(Portfolio.owner_id), Portfolio.owner_id
        )
    else:
        query = query.order_by(func.random())
    # Settling attacks hold an exclusive village lock even after their reservation expires.
    query = query.with_for_update(of=Portfolio, read=True, key_share=True, skip_locked=True)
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
        .options(
            selectinload(Attack.card_results), selectinload(Attack.holdings), selectinload(Attack.broken_buildings)
        )
    )
    if attack is None:
        raise HTTPException(status_code=404, detail="Attack not found")
    if user_id not in {attack.attacker_id, attack.defender_id}:
        raise HTTPException(status_code=403, detail="Not allowed to view this attack")
    return _attack_view(attack, include_holdings=user_id == attack.defender_id)
