"""Kiwoom REST client: access token, current price (ka10001, or many at once with ka10095), market list (ka10099),
minute/day charts (ka10080/ka10081) and a stock's valuation figures (ka10001: PER, PBR, ROE, 250-day range).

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
from datetime import date, datetime, timedelta, timezone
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
CHART_PATH = "/api/dostk/chart"
MARKET_CODES = {"KOSPI": "0", "KOSDAQ": "10"}
TOKEN_EXPIRED = "8005"
KST = timezone(timedelta(hours=9))
MIN_INTERVAL_SECONDS = 0.2  # Kiwoom's own examples space REST calls 0.2 s apart.
RATE_LIMIT_WAITS = (1.0, 3.0, 6.0)
# ka10095 refuses more codes than this in one call ([1634] 허용된 요청 개수를 초과하였습니다).
BATCH_SYMBOLS = 100


class KiwoomError(RuntimeError):
    def __init__(self, code: object, message: str):
        super().__init__(f"Kiwoom error {code}: {message}")
        self.code = str(code)
        self.message = message


class KiwoomTokenError(KiwoomError):
    """No access token: Kiwoom is down or refusing us, so every other call would fail too."""

    def __init__(self, cause: Exception):
        super().__init__("token", str(cause))


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal
    change: Decimal | None  # 전일대비, won, signed
    change_rate: Decimal | None  # 등락율, %, signed
    as_of: datetime
    source: str  # "rest" or "realtime"


@dataclass(frozen=True)
class Candle:
    time: datetime  # KST: the minute's time, or midnight of the day
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class StockInfo:
    """주식기본정보요청 (ka10001) figures Kiwoom computes from the latest filings; null where Kiwoom leaves it blank
    (PER is blank for a loss)."""

    per: Decimal | None
    pbr: Decimal | None
    eps: Decimal | None  # won
    bps: Decimal | None  # won
    roe: Decimal | None  # %
    market_cap: int | None  # won (Kiwoom sends 억원)
    listed_shares: int | None  # Kiwoom sends thousands
    float_rate: Decimal | None  # 유통비율, %
    foreign_exhaustion_rate: Decimal | None  # 외인소진률, %
    high_250: Decimal | None
    high_250_date: date | None
    low_250: Decimal | None
    low_250_date: date | None
    as_of: datetime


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
                try:
                    await self._issue_token()
                except (KiwoomError, httpx.HTTPError) as error:
                    raise KiwoomTokenError(error) from error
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
        quote = self._quote(symbol, await self.post(STOCK_INFO_PATH, "ka10001", {"stk_cd": symbol}))
        if quote is None:
            raise KiwoomError("no_price", f"no current price for {symbol}")
        return quote

    async def quotes(self, symbols: list[str]) -> list[Quote]:
        """Current prices of many symbols, BATCH_SYMBOLS per call (관심종목정보요청 ka10095); a symbol Kiwoom skips
        is left out."""
        wanted = set(symbols)
        quotes = []
        for start in range(0, len(symbols), BATCH_SYMBOLS):
            data = await self.post(STOCK_INFO_PATH, "ka10095", {"stk_cd": "|".join(symbols[start:start + BATCH_SYMBOLS])})
            rows = ((str(row.get("stk_cd") or "").split("_")[0], row) for row in data.get("atn_stk_infr") or [])
            quotes += [q for symbol, row in rows if symbol in wanted and (q := self._quote(symbol, row))]
        return quotes

    @staticmethod
    def _quote(symbol: str, row: dict) -> Quote | None:
        price = to_price(row.get("cur_prc"))
        if not price:
            return None
        return Quote(
            symbol=symbol,
            price=price,
            change=to_decimal(row.get("pred_pre")),
            change_rate=to_decimal(row.get("flu_rt")),
            as_of=datetime.now(timezone.utc),
            source="rest",
        )

    async def stock_info(self, symbol: str) -> StockInfo:
        """Valuation figures from 주식기본정보요청 (ka10001)."""
        row = await self.post(STOCK_INFO_PATH, "ka10001", {"stk_cd": symbol})
        if not row.get("stk_nm"):
            raise KiwoomError("no_stock", f"no stock info for {symbol}")

        def scaled(key: str, factor: int) -> int | None:
            number = to_decimal(row.get(key))
            return int(number * factor) if number is not None else None

        def day(key: str) -> date | None:
            text = str(row.get(key) or "")
            try:
                return datetime.strptime(text, "%Y%m%d").date()
            except ValueError:
                return None

        return StockInfo(
            per=to_decimal(row.get("per")),
            pbr=to_decimal(row.get("pbr")),
            eps=to_decimal(row.get("eps")),
            bps=to_decimal(row.get("bps")),
            roe=to_decimal(row.get("roe")),
            market_cap=scaled("mac", 100_000_000),
            listed_shares=scaled("flo_stk", 1000),
            float_rate=to_decimal(row.get("dstr_rt")),
            foreign_exhaustion_rate=to_decimal(row.get("for_exh_rt")),
            high_250=to_price(row.get("250hgst")),
            high_250_date=day("250hgst_pric_dt"),
            low_250=to_price(row.get("250lwst")),
            low_250_date=day("250lwst_pric_dt"),
            as_of=datetime.now(timezone.utc),
        )

    async def market_list(self, market: str) -> list[dict]:
        """Every listed stock in KOSPI or KOSDAQ (ka10099): code, name, listCount, lastPrice (previous close)."""
        data = await self.post(STOCK_INFO_PATH, "ka10099", {"mrkt_tp": MARKET_CODES[market]})
        return list(data.get("list") or [])

    async def chart(self, symbol: str, interval: str) -> list[Candle]:
        """Adjusted candles, oldest first: 1-minute bars (ka10080, about 900) or days (ka10081, about 600)."""
        if interval == "minute":
            data = await self.post(CHART_PATH, "ka10080", {"stk_cd": symbol, "tic_scope": "1", "upd_stkpc_tp": "1"})
            rows, time_key, time_format = data.get("stk_min_pole_chart_qry"), "cntr_tm", "%Y%m%d%H%M%S"
        else:
            today = datetime.now(KST).strftime("%Y%m%d")
            data = await self.post(CHART_PATH, "ka10081", {"stk_cd": symbol, "base_dt": today, "upd_stkpc_tp": "1"})
            rows, time_key, time_format = data.get("stk_dt_pole_chart_qry"), "dt", "%Y%m%d"
        candles = []
        for row in rows or []:
            values = [to_price(row.get(k)) for k in ("open_pric", "high_pric", "low_pric", "cur_prc")]
            if None in values or not row.get(time_key):
                continue
            candles.append(Candle(
                datetime.strptime(row[time_key], time_format).replace(tzinfo=KST),
                *values, to_decimal(row.get("trde_qty")) or Decimal(0),
            ))
        return candles[::-1]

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
