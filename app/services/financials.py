"""Yearly key accounts per stock from DART, read once from app/data/financials.json.

The file is built offline by analysis/scripts/build_financials.py (DART 다중회사 주요계정, annual reports).
Amounts are millions of won; ratios are computed here so the app does not have to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

FINANCIALS_PATH = Path(__file__).resolve().parents[1] / "data" / "financials.json"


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


@lru_cache
def _load(path: Path = FINANCIALS_PATH) -> dict:
    if not path.exists():
        return {"source": "", "unit": "백만원", "fields": [], "stocks": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def source() -> str:
    return _load().get("source", "")


def financial_years(symbol: str) -> list[FinancialYear]:
    """Oldest first; empty when DART has nothing for the symbol (ETFs, new listings, foreign filers)."""
    data = _load()
    entry = data["stocks"].get(symbol)
    if entry is None:
        return []
    fields = data["fields"]
    return [
        FinancialYear(year=year, statement=fs, **dict(zip(fields, row)))
        for year, fs, row in zip(entry["years"], entry["fs"], entry["rows"])
    ]
