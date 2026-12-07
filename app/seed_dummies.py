"""Add 30 dummy players (PIN 0000) with varied seed money and villages, as PvP opponents.

    python -m app.seed_dummies

Each one looks like a player who finished the tutorial, received extra cash (reason
"seed_grant") and bought their village: players, cash_ledger, orders and portfolio rows
are all written, so every screen works when you sign in as one. Needs DATABASE_URL and the
stock master (`python -m app.krics load`). A nickname that already exists is skipped, never
overwritten, so running it again adds nothing.

shortcut: buy prices are the closes of 2026-12-03 typed in below, not live quotes; the
village's current value still comes from Kiwoom. Read live prices if the gap ever matters.
"""

import asyncio
import re
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.core.auth import hash_pin
from app.db.models import Order, Player, Portfolio, Stock
from app.schemas.auth import NICKNAME_PATTERN
from app.services import tutorial
from app.services.economy import add_cash, add_shares, cash_balance, trade_costs

PIN = "0000"
TUTORIAL_CASH = tutorial.ATTACK_REWARD + tutorial.SELL_PRICE  # 1,200,000: what the tutorial leaves

PRICES = {
    "005930": 201000, "000660": 1337000, "042700": 183200, "009150": 1060000, "034220": 7240, "018260": 232500,
    "373220": 326500, "006400": 478500, "247540": 95400, "086520": 75000, "003670": 190000, "267260": 592000,
    "005380": 280000, "000270": 99000, "012330": 355500, "011200": 23150,
    "105560": 150500, "055550": 87900, "086790": 121900, "316140": 31850, "024110": 19140, "323410": 22900,
    "032830": 280000, "000810": 566000, "138040": 134800, "071050": 161300, "016360": 82400,
    "035420": 169600, "035720": 31750, "259960": 197700, "036570": 188600, "251270": 31550, "263750": 32700,
    "293490": 12200, "112040": 15260, "352820": 182000, "035900": 49400, "041510": 97500, "122870": 50500,
    "017670": 71100, "030200": 44000, "033780": 168800, "015760": 26850, "036460": 35550,
    "004370": 348000, "271560": 113800, "097950": 188200, "282330": 131200, "007070": 20800, "139480": 66000,
    "021240": 99200, "207940": 1308000, "068270": 219000, "128940": 491500, "000100": 79000, "145020": 202500,
    "196170": 193600, "028300": 30200, "302440": 38700,
    "010950": 102300, "096770": 99100, "051910": 232000, "011170": 46700, "005490": 269000, "010130": 870000,
    "012450": 751000, "064350": 75500, "047810": 114200, "272210": 68400, "329180": 272500, "009540": 252500,
    "042660": 52200, "010140": 16600, "034020": 54700,
}

# (nickname, seed money, {symbol: share of the seed money to buy}); what is left stays cash.
# Seed money runs through every tier (2M silver, 5M gold, 10M platinum, 30M diamond, 100M master).
PLAYERS = [
    ("브론즈1", 1_200_000, {"005930": 0.5, "035720": 0.3}),
    ("브론즈2", 1_300_000, {"034220": 0.4, "010140": 0.3, "112040": 0.2}),
    ("브론즈3", 1_500_000, {"024110": 0.35, "316140": 0.35, "015760": 0.2}),
    ("브론즈4", 1_600_000, {"005930": 0.4, "035420": 0.35, "030200": 0.2}),
    ("브론즈5", 1_800_000, {"251270": 0.3, "263750": 0.3, "293490": 0.2, "112040": 0.15}),
    ("브론즈6", 1_900_000, {"086520": 0.95}),
    ("실버1", 2_200_000, {"282330": 0.4, "007070": 0.25, "139480": 0.25}),
    ("실버2", 2_500_000, {"005930": 0.6, "042700": 0.35}),
    ("실버3", 3_000_000, {"033780": 0.3, "017670": 0.25, "055550": 0.25, "015760": 0.15}),
    ("실버4", 3_500_000, {"105560": 0.3, "086790": 0.3, "055550": 0.2, "323410": 0.15}),
    ("실버5", 4_000_000, {"352820": 0.35, "035900": 0.25, "041510": 0.2, "122870": 0.15}),
    ("실버6", 4_500_000, {"196170": 0.5, "028300": 0.3, "302440": 0.15}),
    ("실버7", 4_800_000, {"005930": 0.2, "030200": 0.1}),
    ("골드1", 5_500_000, {"005380": 0.35, "000270": 0.3, "012330": 0.3}),
    ("골드2", 6_000_000, {"373220": 0.35, "006400": 0.3, "247540": 0.2, "003670": 0.1}),
    ("골드3", 6_500_000, {"004370": 0.3, "271560": 0.25, "097950": 0.25, "033780": 0.15}),
    ("골드4", 7_000_000, {"012450": 0.4, "064350": 0.25, "047810": 0.2, "272210": 0.1}),
    ("골드5", 8_000_000, {"005930": 0.15, "105560": 0.12, "005380": 0.12, "068270": 0.12, "035420": 0.1,
        "033780": 0.1, "005490": 0.1, "096770": 0.08, "034020": 0.08}),
    ("골드6", 9_000_000, {"329180": 0.35, "009540": 0.3, "042660": 0.2, "010140": 0.1}),
    ("플래티넘1", 12_000_000, {"005930": 0.98}),
    ("플래티넘2", 15_000_000, {"000660": 0.55, "005930": 0.25, "009150": 0.15}),
    ("플래티넘3", 18_000_000, {"035420": 0.35, "035720": 0.25, "259960": 0.2, "036570": 0.1, "018260": 0.08}),
    ("플래티넘4", 20_000_000, {"010950": 0.3, "096770": 0.25, "051910": 0.25, "011170": 0.1, "036460": 0.08}),
    ("플래티넘5", 25_000_000, {"207940": 0.4, "068270": 0.25, "128940": 0.15, "000100": 0.1, "145020": 0.08}),
    ("다이아1", 40_000_000, {"032830": 0.2, "000810": 0.2, "138040": 0.2, "071050": 0.15, "105560": 0.15,
        "016360": 0.08}),
    ("다이아2", 50_000_000, {"000660": 0.3, "005380": 0.2, "000270": 0.15, "267260": 0.15, "011200": 0.1,
        "010130": 0.08}),
    ("다이아3", 60_000_000, {"017670": 0.2, "030200": 0.15, "033780": 0.2, "015760": 0.15, "004370": 0.1,
        "271560": 0.1, "021240": 0.08}),
    ("다이아4", 80_000_000, {"247540": 0.25, "196170": 0.25, "042700": 0.2, "352820": 0.15, "259960": 0.13}),
    ("마스터1", 150_000_000, {"005930": 0.15, "000660": 0.15, "373220": 0.08, "207940": 0.08, "005380": 0.08,
        "105560": 0.08, "035420": 0.07, "012450": 0.07, "329180": 0.07, "005490": 0.05,
        "033780": 0.05, "017670": 0.05}),
    ("마스터2", 300_000_000, {"000660": 0.4, "005930": 0.3, "042700": 0.15, "009150": 0.13}),
]

assert len({nickname for nickname, _, _ in PLAYERS}) == len(PLAYERS) == 30
for _nickname, _seed, _picks in PLAYERS:
    assert re.fullmatch(NICKNAME_PATTERN, _nickname), _nickname
    assert _seed >= TUTORIAL_CASH and sum(_picks.values()) <= 0.99 and set(_picks) <= set(PRICES), _nickname


async def seed(db) -> tuple[list[str], list[str]]:
    """Add the players that do not exist yet; returns (added, skipped) nicknames."""
    names = dict((await db.execute(select(Stock.symbol, Stock.name).where(Stock.symbol.in_(PRICES)))).all())
    if missing := set(PRICES) - set(names):
        raise SystemExit(f"Not in the stock master (run `python -m app.krics load`): {sorted(missing)}")
    added, skipped = [], []
    for nickname, seed_money, picks in PLAYERS:
        taken = await db.get(Player, nickname) or await db.scalar(select(Portfolio).where(Portfolio.owner_id == nickname))
        if taken is not None:
            skipped.append(nickname)
            continue
        db.add(Player(nickname=nickname, pin_hash=hash_pin(PIN), failed_attempts=0))
        add_cash(db, nickname, tutorial.GRANT, "tutorial_grant")
        add_cash(db, nickname, -tutorial.BUY_PRICE, "tutorial_buy", tutorial.STOCK_SYMBOL)
        add_cash(db, nickname, tutorial.ATTACK_REWARD, "tutorial_reward")
        add_cash(db, nickname, tutorial.SELL_PRICE, "tutorial_sell", tutorial.STOCK_SYMBOL)
        if seed_money > TUTORIAL_CASH:
            add_cash(db, nickname, Decimal(seed_money) - TUTORIAL_CASH, "seed_grant")
        village = Portfolio(owner_id=nickname, holdings=[])
        db.add(village)
        for symbol, share in picks.items():
            price = Decimal(PRICES[symbol])
            quantity = Decimal(int(seed_money * share // PRICES[symbol]))
            if quantity == 0:  # too expensive for this player's money
                continue
            amount = price * quantity
            fee, tax = trade_costs("buy", amount)
            order = Order(
                id=uuid4(), owner_id=nickname, symbol=symbol, name=names[symbol], side="buy",
                quantity=quantity, price=price, amount=amount, fee=fee, tax=tax,
            )
            db.add(order)
            add_cash(db, nickname, -(amount + fee), "buy", str(order.id))
            add_shares(village, symbol, names[symbol], quantity, price)
        await db.flush()
        assert village.holdings and await cash_balance(db, nickname) >= 0, nickname
        added.append(nickname)
    await db.commit()
    return added, skipped


async def main() -> None:
    from app.db.session import SessionLocal, engine

    async with SessionLocal() as db:
        added, skipped = await seed(db)
    await engine.dispose()
    print(f"added {len(added)} players (PIN {PIN})")
    if skipped:
        print(f"skipped {len(skipped)} nicknames that already exist: {', '.join(skipped)}")


if __name__ == "__main__":
    asyncio.run(main())
