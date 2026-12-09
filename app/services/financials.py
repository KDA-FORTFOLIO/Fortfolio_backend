"""Yearly key accounts per stock from DART annual reports, in millions of won (백만원).

Two layers, newest wins per year:
- app/data/financials.json, built once offline by analysis/scripts/build_financials.py (2014-2025, 2,529 stocks);
- financial_years rows the server fetched itself from DART's API (fnlttSinglAcnt) when someone opened the stock
  and a newer annual report could be out. One call returns three years.

An annual report for year Y is due by the end of March Y+1, so from March the server asks DART about year Y-1 for a
stock that lacks it: again every day through May, then once a week. Before March it asks about Y-2.
Ratios are computed here so the app does not have to.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DartCorp, FinancialCheck, FinancialYearRecord
from app.integrations.dart.client import DartClient, DartError

log = logging.getLogger(__name__)

FINANCIALS_PATH = Path(__file__).resolve().parents[1] / "data" / "financials.json"
SOURCE = "DART OpenAPI 주요계정 (사업보고서, 연간)"
KST = timezone(timedelta(hours=9))
REPORT_MONTHS = {3, 4, 5}  # most annual reports are filed in March; stragglers and fixes follow
RECHECK_IN_SEASON = timedelta(days=1)
RECHECK_OFF_SEASON = timedelta(days=7)
RECHECK_AFTER_ERROR = timedelta(hours=1)
CORPS_RELOAD = timedelta(days=1)  # a symbol DART did not know is looked up again after this

# DART account name -> field. 당기순이익(손실) shows up twice per statement with the same amount.
ACCOUNTS = {
    ("IS", "매출액"): "revenue",
    ("IS", "영업이익"): "operating_income",
    ("IS", "법인세차감전 순이익"): "pretax_income",
    ("IS", "당기순이익(손실)"): "net_income",
    ("BS", "유동자산"): "current_assets",
    ("BS", "자산총계"): "assets",
    ("BS", "유동부채"): "current_liabilities",
    ("BS", "부채총계"): "liabilities",
    ("BS", "자본금"): "capital_stock",
    ("BS", "이익잉여금"): "retained_earnings",
    ("BS", "자본총계"): "equity",
}
FIELDS = list(dict.fromkeys(ACCOUNTS.values()))
# A report's own year, then the one and two before it (당기, 전기, 전전기).
COLUMNS = ("thstrm_amount", "frmtrm_amount", "bfefrmtrm_amount")


@dataclass(frozen=True)
class FinancialYear:
    year: int
    statement: str  # 연결 or 별도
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

    @staticmethod
    def _pct(top: int | None, bottom: int | None) -> float | None:
        return round(top / bottom * 100, 1) if top is not None and bottom else None

    @property
    def debt_ratio(self) -> float | None:
        """부채비율 = 부채 ÷ 자본; null when equity is zero or negative."""
        return self._pct(self.liabilities, self.equity) if self.equity and self.equity > 0 else None

    @property
    def operating_margin(self) -> float | None:
        return self._pct(self.operating_income, self.revenue) if self.revenue and self.revenue > 0 else None

    @property
    def net_margin(self) -> float | None:
        return self._pct(self.net_income, self.revenue) if self.revenue and self.revenue > 0 else None

    @property
    def current_ratio(self) -> float | None:
        """유동비율 = 유동자산 ÷ 유동부채."""
        return self._pct(self.current_assets, self.current_liabilities)


def amount(text: str | None) -> int | None:
    """'1,234,567,890' won -> 1,235 (millions); '-' or empty -> None."""
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return round(int(text) / 1_000_000)
    except ValueError:
        return None


def collect(rows: Iterable[dict], columns: int = len(COLUMNS)) -> dict[tuple[str, int], tuple[FinancialYear, str]]:
    """DART key-account rows (fnlttSinglAcnt or fnlttMultiAcnt) -> (stock, year) -> (year's accounts, report number).

    Per stock and year the consolidated statement (CFS, 연결) is used when there is one, else the separate one (OFS,
    별도). A value from the year's own report beats one from a later report's 전기 column, which beats 전전기.
    Only KRW statements; a year with no revenue, assets or net income is dropped.
    """
    # (stock, year, fs_div) -> field -> (value, rank, report)
    found: dict[tuple[str, int, str], dict[str, tuple[int, int, str]]] = defaultdict(dict)
    for row in rows:
        field = ACCOUNTS.get((row.get("sj_div"), row.get("account_nm")))
        stock = row.get("stock_code") or ""
        if field is None or not stock or row.get("currency", "KRW") != "KRW":
            continue
        year, fs, report = int(row["bsns_year"]), row["fs_div"], row.get("rcept_no") or ""
        for rank, column in enumerate(COLUMNS[:columns]):
            value = amount(row.get(column))
            cell = found[(stock, year - rank, fs)]
            if value is not None and (field not in cell or rank < cell[field][1]):
                cell[field] = (value, rank, report)

    out = {}
    for stock, year in sorted({(s, y) for s, y, _ in found}):
        fs = "CFS" if found.get((stock, year, "CFS")) else "OFS"
        cell = found[(stock, year, fs)]
        if not any(k in cell for k in ("revenue", "assets", "net_income")):
            continue
        values = {k: cell[k][0] if k in cell else None for k in FIELDS}
        report = min(cell.values(), key=lambda v: v[1])[2]
        out[(stock, year)] = (FinancialYear(year=year, statement="연결" if fs == "CFS" else "별도", **values), report)
    return out


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── the offline file ──

@lru_cache
def _load(path: Path = FINANCIALS_PATH) -> dict:
    if not path.exists():
        return {"source": "", "unit": "백만원", "fields": [], "stocks": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def file_years(symbol: str) -> list[FinancialYear]:
    """Oldest first; empty when the file has nothing for the symbol (ETFs, new listings, foreign filers)."""
    data = _load()
    entry = data["stocks"].get(symbol)
    if entry is None:
        return []
    fields = data["fields"]
    return [
        FinancialYear(year=year, statement=fs, **dict(zip(fields, row)))
        for year, fs, row in zip(entry["years"], entry["fs"], entry["rows"])
    ]


# ── file + what the server fetched ──

async def stored_years(db: AsyncSession, symbols: list[str]) -> dict[str, list[FinancialYear]]:
    """Oldest first, per symbol; no DART call."""
    years = {s: {y.year: y for y in file_years(s)} for s in symbols}
    for record in await db.scalars(select(FinancialYearRecord).where(FinancialYearRecord.symbol.in_(symbols))):
        years[record.symbol][record.year] = FinancialYear(
            year=record.year, statement=record.statement, **{k: getattr(record, k) for k in FIELDS}
        )
    return {s: [by_year[y] for y in sorted(by_year)] for s, by_year in years.items()}


async def financial_years(db: AsyncSession, symbol: str, dart: DartClient | None = None) -> list[FinancialYear]:
    """Oldest first. With a DART client, first fetches the newest annual report when one may be out."""
    years = (await stored_years(db, [symbol]))[symbol]
    if dart is None:
        return years
    async with _locks[symbol]:  # two players opening the same stock make one DART call
        check = await db.get(FinancialCheck, symbol, populate_existing=True)
        year = year_to_fetch(years[-1].year if years else None, check, _now())
        if year is None:
            return years
        await _fetch(db, dart, symbol, year, have=years[-1].year if years else None)
    return (await stored_years(db, [symbol]))[symbol]


def year_to_fetch(latest: int | None, check: FinancialCheck | None, now: datetime) -> int | None:
    """The business year to ask DART about, or None when the newest report is already here or was asked lately."""
    local = now.astimezone(KST)
    wanted = local.year - 1 if local.month >= 3 else local.year - 2
    if latest is not None and latest >= wanted:
        return None
    if check is not None:
        checked = check.checked_at if check.checked_at.tzinfo else check.checked_at.replace(tzinfo=timezone.utc)
        if check.status == "error":
            wait = RECHECK_AFTER_ERROR
        else:
            wait = RECHECK_IN_SEASON if local.month in REPORT_MONTHS else RECHECK_OFF_SEASON
        if now - checked < wait:
            return None
    return wanted


async def _fetch(db: AsyncSession, dart: DartClient, symbol: str, year: int, have: int | None) -> None:
    status, latest = "ok", None
    try:
        corp = await corp_code(db, dart, symbol)
        if corp is None:
            status = "no_corp"
        else:
            rows = await dart.key_accounts(corp, year)
            if not rows and (have is None or have < year - 1):
                rows = await dart.key_accounts(corp, year - 1)  # last year's report is not out yet
            found = collect(rows)
            for (stock, _), (accounts, report) in found.items():
                if stock == symbol:
                    await db.merge(FinancialYearRecord(symbol=symbol, report=report, **vars(accounts)))
            latest = max((y for s, y in found if s == symbol), default=None)
            status = "ok" if latest is not None else "no_data"
    except DartError as error:
        log.warning("DART financials for %s unavailable: %s", symbol, error)
        status = "error"
    await db.merge(FinancialCheck(symbol=symbol, checked_at=_now(), latest_year=latest, status=status))
    await db.commit()


async def corp_code(db: AsyncSession, dart: DartClient, symbol: str) -> str | None:
    """DART's 8-digit company code for a stock; reloads DART's list at most once a day when the stock is not in it."""
    corp = await db.get(DartCorp, symbol)
    if corp is not None:
        return corp.corp_code
    async with _corps_lock:
        loaded = await db.scalar(select(func.max(DartCorp.loaded_at)))
        if loaded is not None:
            loaded = loaded if loaded.tzinfo else loaded.replace(tzinfo=timezone.utc)
            if _now() - loaded < CORPS_RELOAD:
                corp = await db.get(DartCorp, symbol)
                return corp.corp_code if corp else None
        corps = {c.stock_code: c for c in await dart.corps()}
        now = _now()
        await db.execute(delete(DartCorp))
        await db.execute(insert(DartCorp), [
            {"stock_code": c.stock_code, "corp_code": c.corp_code, "name": c.name[:100], "loaded_at": now}
            for c in corps.values()
        ])
        await db.commit()
    found = corps.get(symbol)
    return found.corp_code if found else None


_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_corps_lock = asyncio.Lock()
