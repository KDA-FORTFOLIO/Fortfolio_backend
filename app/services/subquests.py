"""Sub-quests: six stages of five tasks each; a stage with every task done opens a box (2026-12-09).

A box is one share of a random stock whose price is in the box tier's band. Stocks are
picked by previous close (stocks.last_price), then re-checked against the live price,
which is also the share's buy price.

Tasks are 모험 (learning-mode valleys cleared), 전투 (PvP attacks), 상점 ×2 and 마을. A task done once
stays done (subquest_tasks), so losing assets or selling later does not undo it. A "사기" task is
judged when the stock is bought, from the figures the stock page shows then (Kiwoom PER·PBR·ROE,
DART annual accounts); the rest are judged from the player's record and village when progress is read.

Only the current stage (the first without an opened box) counts (2026-12-10): clearing valleys, attacking,
buying and selling count from when the player got to it, so nothing done earlier completes it on arrival.
A valley cleared before has to be cleared again. What the village holds and total assets are judged as
they are now.
"""

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import httpx
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.quests import quest_defs
from app.db.models import (
    Attack, KricsSector, Order, Portfolio, PortfolioHolding, QuestProgress, Stock, SubquestBox, SubquestTask,
)
from app.integrations.kiwoom.client import KiwoomError, Quote
from app.prices import PriceService
from app.services import tutorial
from app.services.financials import FinancialYear, stored_years

log = logging.getLogger(__name__)

# stage -> (box tier, lowest price, highest price or None), in won; tier codes match game.TIERS ("master" is 영웅).
STAGES = {
    1: ("bronze", Decimal(10_000), Decimal(30_000)),
    2: ("silver", Decimal(30_001), Decimal(50_000)),
    3: ("gold", Decimal(50_001), Decimal(80_000)),
    4: ("platinum", Decimal(80_001), Decimal(130_000)),
    5: ("diamond", Decimal(130_001), Decimal(220_000)),
    6: ("master", Decimal(220_001), None),
}
TRIES = 20  # candidates priced live per box, in one Kiwoom batch call
MARKET_SECTOR = "00"  # 시장 (index ETFs, out of the game); not one of the nine sectors


@dataclass
class Bought:
    """A stock as the shop tasks see it at the moment it is bought."""

    market_cap: Decimal | None
    per: Decimal | None
    pbr: Decimal | None
    roe: Decimal | None
    years: list[FinancialYear]  # oldest first
    top_cap_in_group: bool
    top_margin_in_group: bool


@dataclass
class Record:
    """The player as the other tasks see them."""

    cleared_quests: set[str]  # since the current stage began, repeats included
    attack_stars: list[int]  # PvP attacks made since then, oldest first
    symbols: set[str]  # stocks in the village
    sectors: set[str]  # their KRICS sectors
    all_sectors: set[str]
    total_assets: Decimal
    sold_at_profit: bool  # since the current stage began


@dataclass(frozen=True)
class Task:
    key: str  # adventure, battle, shop1, shop2, village
    title: str
    check: Callable
    on_buy: bool = False  # check takes a Bought, judged in place_order; else a Record


def _last_years(b: Bought, n: int) -> list[FinancialYear]:
    """The last n years if they are n years in a row, else []."""
    last = b.years[-n:]
    return last if len(last) == n and last[-1].year - last[0].year == n - 1 else []


def _latest(b: Bought) -> FinancialYear | None:
    return b.years[-1] if b.years else None


def _profitable(b: Bought) -> bool:
    year = _latest(b)
    return year is not None and year.net_income is not None and year.net_income > 0


def _per_at_most(b: Bought, n: int) -> bool:
    return b.per is not None and 0 < b.per <= n  # Kiwoom leaves PER blank for a loss


def _roe_at_least(b: Bought, n: int) -> bool:
    return b.roe is not None and b.roe >= n


def _debt_at_most(b: Bought, n: int) -> bool:
    year = _latest(b)
    return year is not None and year.debt_ratio is not None and year.debt_ratio <= n


def _current_at_least(b: Bought, n: int) -> bool:
    year = _latest(b)
    return year is not None and year.current_ratio is not None and year.current_ratio >= n


def _operating_profit_3_years(b: Bought) -> bool:
    years = _last_years(b, 3)
    return bool(years) and all(y.operating_income is not None and y.operating_income > 0 for y in years)


def _revenue_up_3_years(b: Bought) -> bool:
    """Three rises in a row, so four years of revenue."""
    revenue = [y.revenue for y in _last_years(b, 4)]
    return len(revenue) == 4 and None not in revenue and revenue[0] < revenue[1] < revenue[2] < revenue[3]


def _cleared(r: Record, codes: list[str]) -> bool:
    return bool(codes) and set(codes) <= r.cleared_quests


def _chapter(n: int) -> list[str]:
    """Valley codes of chapter n, numbered 0-2 like the app (1장 is 0)."""
    return [quest.code for quest in quest_defs().values() if quest.chapter == n]


def _run(stars: list[int], at_least: int, n: int) -> bool:
    """n attacks in a row with at least this many stars each."""
    run = 0
    for count in stars:
        run = run + 1 if count >= at_least else 0
        if run >= n:
            return True
    return False


TASKS: dict[int, list[Task]] = {
    1: [
        Task("adventure", "1-2 화학 항구 깨기", lambda r: _cleared(r, ["stage_2"])),
        Task("battle", "별 1개 받기", lambda r: _run(r.attack_stars, 1, 1)),
        Task("shop1", "시가총액 1조 원 이상 종목 사기", lambda b: b.market_cap is not None and b.market_cap >= 10**12, on_buy=True),
        Task("shop2", "PER 15배 이하 종목 사기", lambda b: _per_at_most(b, 15), on_buy=True),
        Task("village", "서로 다른 종목 2개 갖기", lambda r: len(r.symbols) >= 2),
    ],
    2: [
        Task("adventure", "1장 마을 모두 깨기", lambda r: _cleared(r, _chapter(0))),
        Task("battle", "한 판에 별 2개", lambda r: _run(r.attack_stars, 2, 1)),
        Task("shop1", "서로 다른 섹터 3곳 건물 갖기", lambda r: len(r.sectors) >= 3),
        Task("shop2", "비교 탭에서 같은 업종 시총 1위 종목 사기", lambda b: b.top_cap_in_group, on_buy=True),
        Task("village", "총자산 200만 원 이상", lambda r: r.total_assets >= 2_000_000),
    ],
    3: [
        Task("adventure", "2-1 약초 마을 깨기", lambda r: _cleared(r, ["stage_5"])),
        Task("battle", "2번 연속 별 2개 이상", lambda r: _run(r.attack_stars, 2, 2)),
        Task("shop1", "ROE 10% 이상 종목 사기", lambda b: _roe_at_least(b, 10), on_buy=True),
        Task("shop2", "3년 연속 영업이익 흑자 종목 사기", _operating_profit_3_years, on_buy=True),
        Task("village", "총자산 500만 원 이상", lambda r: r.total_assets >= 5_000_000),
    ],
    4: [
        Task("adventure", "2장 모두 깨기", lambda r: _cleared(r, _chapter(1))),
        Task("battle", "한 판에 별 3개", lambda r: _run(r.attack_stars, 3, 1)),
        Task("shop1", "부채비율 100% 이하 종목 사기", lambda b: _debt_at_most(b, 100), on_buy=True),
        Task("shop2", "유동비율 150% 이상 종목 사기", lambda b: _current_at_least(b, 150), on_buy=True),
        Task("village", "서로 다른 종목 5개 갖기", lambda r: len(r.symbols) >= 5),
    ],
    5: [
        Task("adventure", "3-5 방패 마을 깨기", lambda r: _cleared(r, ["stage_13"])),
        Task("battle", "3번 연속 별 3개", lambda r: _run(r.attack_stars, 3, 3)),
        Task("shop1", "PBR 1배 이하이면서 흑자인 종목 사기",
             lambda b: b.pbr is not None and 0 < b.pbr <= 1 and _profitable(b), on_buy=True),
        Task("shop2", "매출 3년 연속 증가 종목 사기", _revenue_up_3_years, on_buy=True),
        Task("village", "산 값보다 비싸게 팔아 수익 내기", lambda r: r.sold_at_profit),
    ],
    6: [
        Task("adventure", "15곳 모두 깨기", lambda r: _cleared(r, list(quest_defs()))),
        Task("battle", "5번 연속 별 3개", lambda r: _run(r.attack_stars, 3, 5)),
        Task("shop1", "PER 15배 이하, ROE 10% 이상, 부채비율 100% 이하를 모두 맞는 종목 사기",
             lambda b: _per_at_most(b, 15) and _roe_at_least(b, 10) and _debt_at_most(b, 100), on_buy=True),
        Task("shop2", "같은 업종에서 영업이익률 1위 종목 사기", lambda b: b.top_margin_in_group, on_buy=True),
        Task("village", "섹터 도감 완성 (섹터 9곳 모두에서 1종목 이상)",
             lambda r: bool(r.all_sectors) and r.all_sectors <= r.sectors),
    ],
}


def task_code(stage: int, key: str) -> str:
    return f"{stage}.{key}"


def stage_cleared(done: set[str], stage: int) -> bool:
    return all(task_code(stage, task.key) in done for task in TASKS[stage])


async def _mark(db: AsyncSession, owner_id: str, codes: set[str]) -> None:
    if not codes:
        return
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(SubquestTask).values([{"owner_id": owner_id, "code": code} for code in codes])
    # A row from before the stage began does not count, so doing it again moves it to now.
    await db.execute(statement.on_conflict_do_update(
        index_elements=[SubquestTask.owner_id, SubquestTask.code], set_={"done_at": statement.excluded.done_at}
    ))


async def _stage_now(db: AsyncSession, owner_id: str) -> tuple[set[int], int | None, datetime | None]:
    """Opened stages, the current one (None once all are opened) and when it began (None: from the start)."""
    rows = await db.execute(select(SubquestBox.stage, SubquestBox.opened_at).where(SubquestBox.owner_id == owner_id))
    opened = dict(rows.all())
    stage = next((s for s in STAGES if s not in opened), None)
    since = max((at for s, at in opened.items() if stage is None or s < stage), default=None)
    return set(opened), stage, since


async def _bought(db: AsyncSession, prices: PriceService | None, stock: Stock) -> Bought:
    info = None
    if prices is not None:
        try:
            info = await prices.stock_info(stock.symbol)
        except (KiwoomError, httpx.HTTPError) as error:
            log.warning("stock info for %s unavailable, PER·PBR·ROE tasks not judged: %s", stock.symbol, error)
    group = list(await db.scalars(select(Stock.symbol).where(Stock.group_code == stock.group_code)))
    years = await stored_years(db, group)
    margins = {symbol: rows[-1].operating_margin for symbol, rows in years.items() if rows}
    mine = margins.get(stock.symbol)
    top_cap = stock.market_cap is not None and not await db.scalar(
        select(exists().where(Stock.group_code == stock.group_code, Stock.market_cap > stock.market_cap))
    )
    return Bought(
        market_cap=stock.market_cap,
        per=info.per if info else None,
        pbr=info.pbr if info else None,
        roe=info.roe if info else None,
        years=years.get(stock.symbol, []),
        top_cap_in_group=top_cap,
        top_margin_in_group=mine is not None and all(m is None or m <= mine for m in margins.values()),
    )


async def record_buy(db: AsyncSession, prices: PriceService | None, owner_id: str, stock: Stock) -> None:
    """Mark the current stage's "사기" tasks this purchase meets. Call inside the order's transaction."""
    _, stage, _ = await _stage_now(db, owner_id)
    if stage is None:
        return
    bought = await _bought(db, prices, stock)
    await _mark(db, owner_id, {task_code(stage, task.key) for task in TASKS[stage] if task.on_buy and task.check(bought)})


async def record_clear(db: AsyncSession, owner_id: str, quest_code: str) -> None:
    """Note a valley cleared now, again or not, for the current stage. Call inside the clear's transaction."""
    _, stage, _ = await _stage_now(db, owner_id)
    if stage is not None:
        await _mark(db, owner_id, {task_code(stage, quest_code)})


async def _record(
    db: AsyncSession, owner_id: str, total_assets: Decimal, since: datetime | None, cleared_again: set[str]
) -> Record:
    def after(column):
        return () if since is None else (column >= since,)

    held = (
        select(PortfolioHolding.symbol).join(Portfolio)
        .where(Portfolio.owner_id == owner_id, PortfolioHolding.quantity > 0, PortfolioHolding.symbol != tutorial.STOCK_SYMBOL)
    )
    symbols = set(await db.scalars(held))
    return Record(
        cleared_quests=cleared_again | set(await db.scalars(
            select(QuestProgress.quest_code).where(QuestProgress.owner_id == owner_id, *after(QuestProgress.completed_at))
        )),
        attack_stars=list(await db.scalars(
            select(Attack.stars).where(Attack.attacker_id == owner_id, *after(Attack.attacked_at)).order_by(Attack.attacked_at)
        )),
        symbols=symbols,
        sectors=set(await db.scalars(select(Stock.sector_code).where(Stock.symbol.in_(symbols)))) if symbols else set(),
        all_sectors=set(await db.scalars(
            select(KricsSector.code).where(KricsSector.level == 1, KricsSector.code != MARKET_SECTOR)
        )),
        total_assets=total_assets,
        sold_at_profit=bool(await db.scalar(select(exists().where(
            Order.owner_id == owner_id, Order.side == "sell", Order.realized_pnl > 0, *after(Order.created_at)
        )))),
    )


async def progress(db: AsyncSession, owner_id: str, total_assets: Decimal) -> set[str]:
    """Codes of the tasks done: every task of an opened stage, and the current stage's since it began,
    marking the ones met now. Later stages have none yet. The caller commits."""
    opened, stage, since = await _stage_now(db, owner_id)
    done = {task_code(s, task.key) for s in opened for task in TASKS[s]}
    if stage is None:
        return done
    query = select(SubquestTask.code).where(SubquestTask.owner_id == owner_id)
    if since is not None:
        query = query.where(SubquestTask.done_at >= since)
    marks = {code.removeprefix(f"{stage}.") for code in await db.scalars(query) if code.startswith(f"{stage}.")}
    record = await _record(db, owner_id, total_assets, since, marks)  # marks also holds valleys cleared again
    met = {task.key for task in TASKS[stage] if not task.on_buy and task.key not in marks and task.check(record)}
    await _mark(db, owner_id, {task_code(stage, key) for key in met})
    return done | {task_code(stage, task.key) for task in TASKS[stage] if task.key in marks | met}


async def draw_stock(db: AsyncSession, prices: PriceService, stage: int) -> tuple[Stock, Quote] | None:
    """A random stock whose live price is in the stage's band, or None when none of the tries is."""
    _, low, high = STAGES[stage]
    query = select(Stock).where(Stock.last_price >= low)
    if high is not None:
        query = query.where(Stock.last_price <= high)
    candidates = list(await db.scalars(query))
    picks = random.sample(candidates, min(TRIES, len(candidates)))
    found, _ = await prices.quotes([stock.symbol for stock in picks])
    for stock in picks:
        quote = found.get(stock.symbol)
        if quote is not None and low <= quote.price and (high is None or quote.price <= high):
            return stock, quote
    return None
