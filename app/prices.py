"""Current prices for the game: one shared cache in front of Kiwoom.

Every symbol is fetched from Kiwoom at most once per REST_TTL however many
players hold it. With the real-time feed on, a priced symbol is also
subscribed to 0B ticks, and while the feed is live its cached price is current
without further REST calls.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.integrations.kiwoom.client import KiwoomClient, KiwoomError, Quote
from app.integrations.kiwoom.realtime import RealtimeFeed

log = logging.getLogger(__name__)

REST_TTL = timedelta(seconds=60)


class PriceService:
    def __init__(self, client: KiwoomClient, *, realtime: bool = False, rest_ttl: timedelta = REST_TTL):
        self._client = client
        self._cache: dict[str, Quote] = {}
        self._rest_ttl = rest_ttl
        self._fetch_lock = asyncio.Lock()
        self.feed = RealtimeFeed(client, self._store) if realtime else None

    def _store(self, quote: Quote) -> None:
        self._cache[quote.symbol] = quote

    def _fresh(self, quote: Quote | None) -> bool:
        if quote is None:
            return False
        if self.feed is not None and self.feed.is_live(quote.symbol):
            return True
        return datetime.now(timezone.utc) - quote.as_of < self._rest_ttl

    async def quotes(self, symbols: list[str]) -> tuple[dict[str, Quote], list[str]]:
        """Prices for the symbols, and the symbols Kiwoom could not price (with no older price to fall back on)."""
        symbols = list(dict.fromkeys(symbols))
        if self.feed is not None:
            await self.feed.subscribe(symbols)
        async with self._fetch_lock:  # concurrent requests for the same symbol share one fetch
            for symbol in symbols:
                if self._fresh(self._cache.get(symbol)):
                    continue
                try:
                    self._store(await self._client.quote(symbol))
                except (KiwoomError, httpx.HTTPError) as error:
                    log.warning("price for %s failed: %s", symbol, error)
        found = {s: self._cache[s] for s in symbols if s in self._cache}
        return found, [s for s in symbols if s not in found]

    def start(self) -> None:
        if self.feed is not None:
            self.feed.start()

    async def aclose(self) -> None:
        if self.feed is not None:
            await self.feed.stop()
        await self._client.aclose()


def build_price_service() -> PriceService | None:
    credentials = settings.kiwoom_credentials
    if credentials is None:
        return None
    client = KiwoomClient(settings.kiwoom_mode, *credentials)
    return PriceService(client, realtime=settings.kiwoom_realtime)


def get_price_service(request: Request) -> PriceService:
    service = getattr(request.app.state, "prices", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Prices are unavailable: KIWOOM_APP_KEY and KIWOOM_SECRET_KEY are not set",
        )
    return service
