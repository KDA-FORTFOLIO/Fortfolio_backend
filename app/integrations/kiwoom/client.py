"""Kiwoom REST client: access token and the current price of one stock (ka10001).

Kiwoom answers business errors with HTTP 200; success or failure is only in
the body's return_code. Numbers come back as strings, and price fields carry
a sign that marks the direction against yesterday (-71900 = 71,900 won, down),
so a price is the absolute value.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx

log = logging.getLogger(__name__)

REST_HOSTS = {"mock": "https://mockapi.kiwoom.com", "live": "https://api.kiwoom.com"}
WS_URLS = {
    "mock": "wss://mockapi.kiwoom.com:10000/api/dostk/websocket",
    "live": "wss://api.kiwoom.com:10000/api/dostk/websocket",
}
TOKEN_PATH = "/oauth2/token"
STOCK_INFO_PATH = "/api/dostk/stkinfo"
TOKEN_EXPIRED = "8005"
KST = timezone(timedelta(hours=9))
MIN_INTERVAL_SECONDS = 0.2  # Kiwoom's own examples space REST calls 0.2 s apart.
RATE_LIMIT_WAITS = (1.0, 3.0, 6.0)


class KiwoomError(RuntimeError):
    def __init__(self, code: object, message: str):
        super().__init__(f"Kiwoom error {code}: {message}")
        self.code = str(code)
        self.message = message


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal
    change: Decimal | None  # 전일대비, won, signed
    change_rate: Decimal | None  # 등락율, %, signed
    as_of: datetime
    source: str  # "rest" or "realtime"


def to_decimal(value: object) -> Decimal | None:
    """'+72,000' -> 72000, '-1.25' -> -1.25, '' -> None."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text in {"", "+", "-"}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def to_price(value: object) -> Decimal | None:
    number = to_decimal(value)
    return abs(number) if number is not None else None


class KiwoomClient:
    def __init__(
        self,
        mode: str,
        app_key: str,
        secret_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        min_interval: float = MIN_INTERVAL_SECONDS,
    ):
        if mode not in REST_HOSTS:
            raise ValueError(f"KIWOOM_MODE must be mock or live, not {mode!r}")
        self.mode = mode
        self.ws_url = WS_URLS[mode]
        self._app_key = app_key
        self._secret_key = secret_key
        self._http = httpx.AsyncClient(base_url=REST_HOSTS[mode], timeout=10.0, transport=transport)
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._token_lock = asyncio.Lock()
        self._turn_lock = asyncio.Lock()
        self._min_interval = min_interval
        self._last_call = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def token(self, *, refresh: bool = False) -> str:
        async with self._token_lock:
            if refresh or self._token is None or time.monotonic() >= self._token_expires_at:
                await self._issue_token()
            assert self._token is not None
            return self._token

    async def _issue_token(self) -> None:
        response = await self._http.post(
            TOKEN_PATH,
            headers={"Content-Type": "application/json;charset=UTF-8"},
            json={"grant_type": "client_credentials", "appkey": self._app_key, "secretkey": self._secret_key},
        )
        body = self._json(response)
        self._raise_for_code(body)
        token = body.get("token")
        if not token:
            raise KiwoomError("token", "token missing from the token response")
        lifetime = timedelta(hours=6)
        expires = str(body.get("expires_dt") or "")
        try:
            lifetime = datetime.strptime(expires, "%Y%m%d%H%M%S").replace(tzinfo=KST) - datetime.now(KST)
        except ValueError:
            pass
        self._token = str(token)
        # Renew a minute early so a request never goes out with a token about to lapse.
        self._token_expires_at = time.monotonic() + max(lifetime.total_seconds() - 60, 60)

    async def _wait_turn(self) -> None:
        async with self._turn_lock:
            wait = self._last_call + self._min_interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()

    async def post(self, path: str, api_id: str, body: dict) -> dict:
        """One TR call, with one token renewal on 8005 and short waits on HTTP 429."""
        refreshed = False
        waits = list(RATE_LIMIT_WAITS)
        while True:
            await self._wait_turn()
            token = await self.token(refresh=False)
            response = await self._http.post(
                path,
                json=body,
                headers={
                    "Content-Type": "application/json;charset=UTF-8",
                    "api-id": api_id,
                    "authorization": f"Bearer {token}",
                },
            )
            if response.status_code == 429 and waits:
                await asyncio.sleep(waits.pop(0))
                continue
            data = self._json(response)
            code = data.get("return_code")
            message = str(data.get("return_msg") or "")
            if code in (None, 0, "0"):
                return data
            if not refreshed and (str(code) == TOKEN_EXPIRED or TOKEN_EXPIRED in message):
                refreshed = True
                await self.token(refresh=True)
                continue
            raise KiwoomError(code, message)

    async def quote(self, symbol: str) -> Quote:
        """Current price from 주식기본정보요청 (ka10001). Outside market hours it is the last trade."""
        data = await self.post(STOCK_INFO_PATH, "ka10001", {"stk_cd": symbol})
        price = to_price(data.get("cur_prc"))
        if not price:
            raise KiwoomError("no_price", f"no current price for {symbol}")
        return Quote(
            symbol=symbol,
            price=price,
            change=to_decimal(data.get("pred_pre")),
            change_rate=to_decimal(data.get("flu_rt")),
            as_of=datetime.now(timezone.utc),
            source="rest",
        )

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            body = response.json()
        except ValueError:
            response.raise_for_status()
            raise KiwoomError(response.status_code, "response is not JSON") from None
        if not isinstance(body, dict):
            raise KiwoomError(response.status_code, "unexpected response shape")
        if response.status_code >= 400 and body.get("return_code") in (None, 0, "0"):
            raise KiwoomError(response.status_code, str(body.get("return_msg") or response.reason_phrase))
        return body

    @staticmethod
    def _raise_for_code(body: dict) -> None:
        code = body.get("return_code")
        if code not in (None, 0, "0"):
            raise KiwoomError(code, str(body.get("return_msg") or ""))
