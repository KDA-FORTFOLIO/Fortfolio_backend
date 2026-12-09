"""Market cap on the stock master, refreshed once a day from Kiwoom ka10099.

Market cap = listed shares x previous close, so it changes once a day. The
loop checks every hour and refreshes when the last refresh was before today
(KST), which also covers a server that slept through the night.
"""

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Stock
from app.db.session import SessionLocal
from app.integrations.kiwoom.client import KST, MARKET_CODES, KiwoomClient, to_decimal

log = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 3600


async def refresh(client: KiwoomClient, db: AsyncSession) -> int:
    """Write today's market cap and previous close onto every stock in the master; returns how many were updated."""
    caps: dict[str, tuple[Decimal, Decimal]] = {}
    for market in MARKET_CODES:
        for row in await client.market_list(market):
            shares, price = to_decimal(row.get("listCount")), to_decimal(row.get("lastPrice"))
            if row.get("code") and shares and price:
                caps[row["code"]] = shares * price, price
    known = set(await db.scalars(select(Stock.symbol)))
    now = datetime.now(timezone.utc)
    rows = [
        {"symbol": s, "market_cap": cap, "last_price": price, "market_cap_as_of": now}
        for s, (cap, price) in caps.items() if s in known
    ]
    if rows:
        await db.execute(update(Stock), rows)
        await db.commit()
    return len(rows)


async def is_stale(db: AsyncSession) -> bool:
    last = await db.scalar(select(func.max(Stock.market_cap_as_of)))
    if last is None:
        return True
    if last.tzinfo is None:  # SQLite drops the zone
        last = last.replace(tzinfo=timezone.utc)
    return last.astimezone(KST).date() < datetime.now(KST).date()


async def keep_fresh(client: KiwoomClient) -> None:
    while True:
        try:
            async with SessionLocal() as db:
                if await is_stale(db):
                    log.info("market caps refreshed for %d stocks", await refresh(client, db))
        except Exception:  # keep the loop alive; the next check retries
            log.exception("market cap refresh failed")
        await asyncio.sleep(CHECK_EVERY_SECONDS)
