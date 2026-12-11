"""Add 30 dummy players (PIN 0000) with varied seed money and villages, as PvP opponents.

    python -m app.seed_dummies            add the ones that are missing
    python -m app.seed_dummies --reset    delete the 30 and add them again (after editing PLAYERS)

Each one looks like a player who finished the tutorial, received extra cash (reason
"seed_grant") and bought their village: players, cash_ledger, orders and portfolio rows
are all written, so every screen works when you sign in as one. Needs DATABASE_URL and the
stock master (`python -m app.krics load`). A nickname that already exists is skipped, never
overwritten, so running it again adds nothing. --reset removes only the 30 nicknames below
with their cash, orders, quests, hand and village; attacks they were part of stay.

shortcut: buy prices are the closes of 2026-12-03 typed in below, not live quotes; the
village's current value still comes from Kiwoom. Read live prices if the gap ever matters.
"""

import argparse
import asyncio
import re
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, select

from app.core.auth import hash_pin
from app.db.models import CardHand, CashEntry, Order, Player, Portfolio, QuestProgress, Stock
from app.schemas.auth import NICKNAME_PATTERN
from app.services import tutorial
from app.services.economy import add_cash, add_shares, cash_balance, trade_costs

PIN = "0000"
TUTORIAL_CASH = tutorial.ATTACK_REWARD + tutorial.SELL_PRICE  # 1,200,000: what the tutorial leaves

PRICES = {
    "005930": 201000, "000660": 1337000, "042700": 183200, "009150": 1060000, "034220": 7240, "018260": 232500,
    "373220": 326500, "247540": 95400, "086520": 75000, "267260": 592000,
    "005380": 280000, "000270": 99000, "012330": 355500, "011200": 23150,
    "105560": 150500, "055550": 87900, "086790": 121900, "316140": 31850, "024110": 19140, "323410": 22900,
    "032830": 280000, "000810": 566000, "138040": 134800, "071050": 161300, "016360": 82400,
    "035420": 169600, "035720": 31750, "259960": 197700, "251270": 31550, "263750": 32700,
    "293490": 12200, "112040": 15260, "352820": 182000, "035900": 49400, "041510": 97500,
    "017670": 71100, "030200": 44000, "033780": 168800, "015760": 26850, "036460": 35550,
    "004370": 348000, "271560": 113800, "282330": 131200, "007070": 20800, "139480": 66000,
    "021240": 99200, "207940": 1308000, "068270": 219000, "128940": 491500, "000100": 79000,
    "196170": 193600, "028300": 30200,
    "010950": 102300, "096770": 99100, "051910": 232000, "005490": 269000, "010130": 870000,
    "003490": 31150, "004020": 27800,
    "012450": 751000, "064350": 75500, "047810": 114200, "329180": 272500, "009540": 252500,
    "042660": 52200, "010140": 16600, "034020": 54700,
}

# (nickname, seed money, {symbol: share of the seed money to buy}); what is left stays cash.
# Seed money runs through every tier (10M silver, 30M gold, 100M platinum, 1B diamond; 마스터 = the richest).
# Most villages span 3 or more KRICS sectors; six are left in one sector on purpose (marked).
PLAYERS = [
    ("브론즈1", 1_200_000, {"005930": 0.34, "035720": 0.2, "316140": 0.2, "015760": 0.15}),
    ("브론즈2", 2_000_000, {"034220": 0.25, "010140": 0.25, "004020": 0.2, "112040": 0.15, "007070": 0.1}),
    ("브론즈3", 3_500_000, {"024110": 0.3, "316140": 0.2, "015760": 0.2, "030200": 0.15, "028300": 0.1}),
    ("브론즈4", 5_000_000, {"005930": 0.38, "035420": 0.22, "003490": 0.15, "139480": 0.15}),
    ("브론즈5", 7_000_000, {"251270": 0.25, "263750": 0.25, "293490": 0.15, "034220": 0.15, "323410": 0.15}),
    ("브론즈6", 9_000_000, {"086520": 0.95}),  # one stock
    ("실버1", 11_000_000, {"282330": 0.3, "139480": 0.15, "000270": 0.2, "055550": 0.2, "036460": 0.1}),
    ("실버2", 13_000_000, {"005930": 0.4, "042700": 0.3, "017670": 0.15, "000100": 0.1}),
    ("실버3", 15_000_000, {"033780": 0.3, "017670": 0.25, "055550": 0.25, "015760": 0.15}),
    ("실버4", 18_000_000, {"105560": 0.3, "086790": 0.3, "055550": 0.2, "323410": 0.15}),  # banks only
    ("실버5", 21_000_000, {"352820": 0.3, "035900": 0.2, "041510": 0.15, "021240": 0.15, "016360": 0.15}),
    ("실버6", 24_000_000, {"196170": 0.35, "028300": 0.2, "068270": 0.15, "034020": 0.15, "035720": 0.1}),
    ("실버7", 28_000_000, {"005930": 0.15, "030200": 0.08, "004020": 0.05, "271560": 0.05}),  # mostly cash
    ("골드1", 33_000_000, {"005380": 0.3, "000270": 0.2, "005930": 0.2, "105560": 0.15, "096770": 0.1}),
    ("골드2", 40_000_000, {"373220": 0.3, "247540": 0.15, "051910": 0.2, "005490": 0.15, "012330": 0.15}),
    ("골드3", 48_000_000, {"004370": 0.25, "271560": 0.2, "033780": 0.2, "000100": 0.15, "017670": 0.15}),
    ("골드4", 56_000_000, {"012450": 0.35, "064350": 0.2, "047810": 0.15, "018260": 0.15, "010130": 0.13}),
    ("골드5", 68_000_000, {"005930": 0.15, "105560": 0.12, "005380": 0.12, "068270": 0.12, "035420": 0.1,
        "033780": 0.1, "005490": 0.1, "096770": 0.08, "034020": 0.08}),
    ("골드6", 85_000_000, {"329180": 0.35, "009540": 0.3, "042660": 0.2, "010140": 0.1}),  # shipbuilders only
    ("플래티넘1", 120_000_000, {"005930": 0.98}),  # one stock
    ("플래티넘2", 200_000_000, {"000660": 0.45, "005930": 0.2, "005380": 0.15, "000810": 0.15}),
    ("플래티넘3", 300_000_000, {"035420": 0.25, "035720": 0.15, "259960": 0.15, "018260": 0.1, "068270": 0.15,
        "138040": 0.15}),
    ("플래티넘4", 450_000_000, {"010950": 0.25, "051910": 0.2, "015760": 0.1, "005490": 0.15, "267260": 0.15,
        "011200": 0.1}),
    ("플래티넘5", 700_000_000, {"207940": 0.3, "068270": 0.2, "128940": 0.1, "033780": 0.15, "032830": 0.1,
        "017670": 0.1}),
    ("다이아1", 1_100_000_000, {"032830": 0.2, "000810": 0.2, "138040": 0.2, "071050": 0.15, "105560": 0.15,
        "016360": 0.08}),  # financials only
    ("다이아2", 1_500_000_000, {"000660": 0.3, "005380": 0.2, "000270": 0.15, "267260": 0.15, "011200": 0.1,
        "010130": 0.08}),
    ("다이아3", 2_000_000_000, {"017670": 0.2, "030200": 0.15, "033780": 0.2, "015760": 0.15, "004370": 0.1,
        "271560": 0.1, "021240": 0.08}),
    ("다이아4", 3_000_000_000, {"247540": 0.25, "196170": 0.25, "042700": 0.2, "352820": 0.15, "259960": 0.13}),
    ("마스터1", 5_000_000_000, {"005930": 0.15, "000660": 0.15, "373220": 0.08, "207940": 0.08, "005380": 0.08,
        "105560": 0.08, "035420": 0.07, "012450": 0.07, "329180": 0.07, "005490": 0.05,
        "033780": 0.05, "017670": 0.05}),
    ("마스터2", 10_000_000_000, {"000660": 0.4, "005930": 0.3, "042700": 0.15, "009150": 0.13}),  # semiconductors only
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


async def remove(db) -> None:
    """Delete the dummy players and what they own (not committed here). Holdings go with the village."""
    nicknames = [nickname for nickname, _, _ in PLAYERS]
    owned = [CashEntry.owner_id, Order.owner_id, QuestProgress.owner_id, CardHand.owner_id, Portfolio.owner_id, Player.nickname]
    for column in owned:
        await db.execute(delete(column.class_).where(column.in_(nicknames)))


async def main() -> None:
    from app.db.session import SessionLocal, engine

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete the 30 dummy players first")
    args = parser.parse_args()
    async with SessionLocal() as db:
        if args.reset:
            await remove(db)  # same transaction as the seed: all 30 are replaced or nothing changes
        added, skipped = await seed(db)
    await engine.dispose()
    print(f"added {len(added)} players (PIN {PIN})")
    if skipped:
        print(f"skipped {len(skipped)} nicknames that already exist: {', '.join(skipped)}")


if __name__ == "__main__":
    asyncio.run(main())
