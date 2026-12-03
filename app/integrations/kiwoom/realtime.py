"""Kiwoom real-time ticks over one websocket: 0B (주식체결) for the symbols we price.

Protocol: connect -> {"trnm": "LOGIN", "token": ...} -> wait for LOGIN with
return_code 0 -> {"trnm": "REG", ...}. The server sends {"trnm": "PING"},
which must be echoed back unchanged. Ticks arrive as {"trnm": "REAL", "data":
[{"type": "0B", "item": "005930", "values": {"10": "+72000", ...}}]}, where
values are keyed by FID: 10 현재가, 11 전일대비, 12 등락율, 20 체결시간.
Only LOGIN/REG/REMOVE answers carry return_code. Subscriptions do not survive a
reconnect, so every reconnect logs in and registers the whole set again.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone

import websockets

from app.integrations.kiwoom.client import KiwoomClient, Quote, to_decimal, to_price

log = logging.getLogger(__name__)

TICK_TYPE = "0B"
GROUP_NO = "1"
CHUNK = 100  # symbols per REG message
RECONNECT_WAITS = (1, 2, 5, 10, 30)


class RealtimeFeed:
    def __init__(
        self,
        client: KiwoomClient,
        on_quote: Callable[[Quote], None],
        *,
        connect: Callable = websockets.connect,
    ):
        self._client = client
        self._on_quote = on_quote
        self._connect = connect
        self._symbols: set[str] = set()
        self._ws = None
        self._live = False
        self._task: asyncio.Task | None = None

    @property
    def live(self) -> bool:
        """Logged in and receiving: subscribed symbols' last tick is the current price."""
        return self._live

    def is_live(self, symbol: str) -> bool:
        return self._live and symbol in self._symbols

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="kiwoom-realtime")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._live = False

    async def subscribe(self, symbols: list[str]) -> None:
        new = sorted(set(symbols) - self._symbols)
        if not new:
            return
        self._symbols.update(new)
        if self._ws is not None and self._live:
            await self._register(self._ws, new)

    async def _run(self) -> None:
        attempt = 0
        while True:
            try:
                async with self._connect(self._client.ws_url, ping_interval=None) as ws:
                    await self._login(ws)
                    self._ws = ws
                    self._live = True
                    attempt = 0
                    log.info("kiwoom realtime connected, %d symbols", len(self._symbols))
                    if self._symbols:
                        await self._register(ws, sorted(self._symbols))
                    async for raw in ws:
                        await self.handle(ws, raw)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # reconnect on anything: network, login, protocol
                log.warning("kiwoom realtime dropped: %s", error)
            finally:
                self._ws = None
                self._live = False
            await asyncio.sleep(RECONNECT_WAITS[min(attempt, len(RECONNECT_WAITS) - 1)])
            attempt += 1

    async def _login(self, ws) -> None:
        refreshed = False
        await self._send(ws, {"trnm": "LOGIN", "token": await self._client.token()})
        async for raw in ws:
            message = json.loads(raw)
            trnm = str(message.get("trnm", "")).upper()
            if trnm == "PING":
                await self._send(ws, message)
            elif trnm == "LOGIN":
                code = str(message.get("return_code", "0"))
                if code == "0":
                    return
                if not refreshed and "8005" in code + str(message.get("return_msg", "")):
                    refreshed = True
                    await self._send(ws, {"trnm": "LOGIN", "token": await self._client.token(refresh=True)})
                    continue
                raise RuntimeError(f"LOGIN failed {code}: {message.get('return_msg')}")
        raise RuntimeError("socket closed before LOGIN answered")

    async def _register(self, ws, symbols: list[str]) -> None:
        for start in range(0, len(symbols), CHUNK):
            await self._send(
                ws,
                {
                    "trnm": "REG",
                    "grp_no": GROUP_NO,
                    "refresh": "1",  # "0" would drop everything registered before
                    "data": [{"item": symbols[start : start + CHUNK], "type": [TICK_TYPE]}],
                },
            )

    async def handle(self, ws, raw: str | bytes) -> None:
        message = json.loads(raw)
        trnm = str(message.get("trnm", "")).upper()
        if trnm == "PING":
            await self._send(ws, message)
        elif trnm in {"REG", "REMOVE"}:
            if str(message.get("return_code", "0")) != "0":
                log.warning("kiwoom %s failed: %s %s", trnm, message.get("return_code"), message.get("return_msg"))
        elif trnm == "REAL":
            for row in message.get("data") or []:
                quote = self.parse_tick(row)
                if quote is not None:
                    self._on_quote(quote)

    @staticmethod
    def parse_tick(row: dict) -> Quote | None:
        if row.get("type") != TICK_TYPE:
            return None
        values = row.get("values") or {}
        price = to_price(values.get("10"))
        symbol = str(row.get("item") or "")
        if not price or not symbol:
            return None
        return Quote(
            symbol=symbol,
            price=price,
            change=to_decimal(values.get("11")),
            change_rate=to_decimal(values.get("12")),
            as_of=datetime.now(timezone.utc),
            source="realtime",
        )

    @staticmethod
    async def _send(ws, message: dict) -> None:
        await ws.send(json.dumps(message, ensure_ascii=False))
