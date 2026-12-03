"""Load the KRICS CSV and the manual overrides into the stocks table."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.stock import Stock
from app.krics.fetch import DEFAULT_CSV_PATH
from app.krics.taxonomy import sector_of

DEFAULT_OVERRIDES_PATH = DEFAULT_CSV_PATH.parent / "stock_sector_overrides.csv"


def read_rows(path: Path, source: str) -> list[dict]:
    """Rows ready for the stocks table. Rejects unknown group codes and duplicates."""
    rows: dict[str, dict] = {}
    with path.open(encoding="utf-8") as handle:
        for line, raw in enumerate(csv.DictReader(handle), start=2):
            symbol = raw["symbol"].strip()
            if not symbol:
                raise ValueError(f"{path.name}:{line}: empty symbol")
            if symbol in rows:
                raise ValueError(f"{path.name}:{line}: {symbol} appears twice")
            group_code = raw["group_code"].strip()
            try:
                sector_code = sector_of(group_code)
            except ValueError as error:
                raise ValueError(f"{path.name}:{line}: {error}") from None
            classified_on = (raw.get("classified_on") or "").strip()
            rows[symbol] = {
                "symbol": symbol,
                "name": raw["name"].strip(),
                "market": raw["market"].strip(),
                "sector_code": sector_code,
                "group_code": group_code,
                "source": source,
                "classified_on": date.fromisoformat(classified_on) if classified_on else None,
            }
    return list(rows.values())


async def load_stocks(
    session: AsyncSession,
    krx_csv: Path = DEFAULT_CSV_PATH,
    overrides_csv: Path | None = DEFAULT_OVERRIDES_PATH,
    prune: bool = False,
) -> dict[str, int]:
    """Upsert KRX rows, then manual rows on top (a manual row wins).

    prune=True deletes KRX-sourced stocks missing from the new CSV (delisted).
    Manual rows are never pruned.
    """
    merged = {row["symbol"]: row for row in read_rows(krx_csv, "krx")}
    manual = read_rows(overrides_csv, "manual") if overrides_csv and overrides_csv.exists() else []
    merged.update({row["symbol"]: row for row in manual})

    existing = {stock.symbol: stock for stock in (await session.scalars(select(Stock))).unique()}
    inserted = updated = 0
    for symbol, row in merged.items():
        stock = existing.get(symbol)
        if stock is None:
            session.add(Stock(**row))
            inserted += 1
        elif any(getattr(stock, key) != value for key, value in row.items()):
            for key, value in row.items():
                setattr(stock, key, value)
            updated += 1

    pruned = 0
    if prune:
        stale = [s for s, stock in existing.items() if stock.source == "krx" and s not in merged]
        if stale:
            await session.execute(delete(Stock).where(Stock.symbol.in_(stale)))
        pruned = len(stale)

    await session.commit()
    return {"total": len(merged), "manual": len(manual), "inserted": inserted, "updated": updated, "pruned": pruned}
