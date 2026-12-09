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
from app.integrations.kiwoom.client import Candle, KiwoomClient, KiwoomError, KiwoomTokenError, Quote, StockInfo
from app.integrations.kiwoom.realtime import RealtimeFeed

log = logging.getLogger(__name__)

REST_TTL = timedelta(seconds=60)
CHART_TTL = {"minute": timedelta(seconds=30), "day": timedelta(minutes=10)}
INFO_TTL = timedelta(minutes=10)  # PER·PBR move with the price; the filings behind them change a few times a year


class PriceService:
    def __init__(self, client: KiwoomClient, *, realtime: bool = False, rest_ttl: timedelta = REST_TTL):
        self._client = client
        self._cache: dict[str, Quote] = {}
        self._rest_ttl = rest_ttl
        self._fetch_lock = asyncio.Lock()
        self._charts: dict[tuple[str, str], tuple[datetime, list[Candle]]] = {}
        self._chart_lock = asyncio.Lock()
        self._infos: dict[str, StockInfo] = {}
        self._info_lock = asyncio.Lock()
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
            await self._fetch([s for s in symbols if not self._fresh(self._cache.get(s))])
        found = {s: self._cache[s] for s in symbols if s in self._cache}
        return found, [s for s in symbols if s not in found]

    async def _fetch(self, symbols: list[str]) -> None:
        """One ka10095 call for all; ka10001 one by one only for what it left out. Gives up when Kiwoom is unreachable."""
        if not symbols:
            return
        try:
            for quote in await self._client.quotes(symbols):
                self._store(quote)
        except (KiwoomTokenError, httpx.HTTPError) as error:
            log.warning("prices unavailable: %s", error)
            return
        except KiwoomError as error:
            log.warning("batch price call failed, asking one by one: %s", error)
        for symbol in symbols:
            if self._fresh(self._cache.get(symbol)):
                continue
            try:
                self._store(await self._client.quote(symbol))
            except (KiwoomTokenError, httpx.HTTPError) as error:
                log.warning("prices unavailable: %s", error)
                return
            except KiwoomError as error:
                log.warning("price for %s failed: %s", symbol, error)

    @property
    def client(self) -> KiwoomClient:
        return self._client

    async def chart(self, symbol: str, interval: str) -> tuple[datetime, list[Candle]]:
        """Candles fetched at most once per CHART_TTL per symbol and interval; raises KiwoomError."""
        key = (symbol, interval)
        async with self._chart_lock:
            cached = self._charts.get(key)
            if cached is None or datetime.now(timezone.utc) - cached[0] >= CHART_TTL[interval]:
                # shortcut: the cache keeps every symbol ever charted; add eviction if memory grows.
                cached = self._charts[key] = (datetime.now(timezone.utc), await self._client.chart(symbol, interval))
        return cached

    async def stock_info(self, symbol: str) -> StockInfo:
        """Valuation figures fetched at most once per INFO_TTL per symbol; raises KiwoomError."""
        async with self._info_lock:
            cached = self._infos.get(symbol)
            if cached is None or datetime.now(timezone.utc) - cached.as_of >= INFO_TTL:
                # shortcut: like the chart cache, every symbol ever opened stays; add eviction if memory grows.
                cached = self._infos[symbol] = await self._client.stock_info(symbol)
        return cached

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
