import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app.integrations.kiwoom import client as client_module
from app.integrations.kiwoom.client import KiwoomClient, KiwoomError, Quote, to_decimal, to_price
from app.integrations.kiwoom.realtime import RealtimeFeed
from app.main import app
from app.prices import PriceService

pytestmark = pytest.mark.anyio

HEADERS = {"X-Debug-User-ID": "player"}


def kiwoom_transport(handler_log: list, *, info=None, token_codes=None):
    """Fake Kiwoom REST: /oauth2/token, ka10001 and ka10095 (codes joined by |, unknown ones left out)."""
    token_codes = list(token_codes or [])
    issued = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        handler_log.append((request.url.path, request.headers.get("api-id"), body))
        if request.url.path == "/oauth2/token":
            issued["n"] += 1
            return httpx.Response(200, json={"return_code": 0, "token": f"T{issued['n']}", "expires_dt": "29991231235959"})
        if token_codes:
            code = token_codes.pop(0)
            return httpx.Response(200, json={"return_code": code, "return_msg": "인증 실패[8005:Token이 유효하지 않습니다]"})
        if request.headers.get("api-id") == "ka10095":
            if body["stk_cd"].count("|") >= 100:  # Kiwoom's limit, as the live server answers it
                return httpx.Response(200, json={"return_code": 5, "return_msg": "허용된 요청 개수를 초과하였습니다[1634]"})
            rows = [{"stk_cd": c, **(info or {})[c]} for c in body["stk_cd"].split("|") if c in (info or {})]
            return httpx.Response(200, json={"return_code": 0, "atn_stk_infr": rows})
        data = (info or {}).get(body["stk_cd"])
        if data is None:
            return httpx.Response(200, json={"return_code": 2, "return_msg": "no such stock"})
        return httpx.Response(200, json={"return_code": 0, **data})

    return httpx.MockTransport(handler)


SAMSUNG = {"cur_prc": "-71,900", "pred_pre": "-600", "flu_rt": "-0.83", "stk_nm": "삼성전자"}


def test_number_parsing():
    assert to_decimal("+72,000") == Decimal("72000")
    assert to_decimal("-1.25") == Decimal("-1.25")
    assert to_decimal("") is None and to_decimal("-") is None and to_decimal(None) is None
    assert to_price("-71900") == Decimal("71900")


async def test_quote_reuses_token_and_reads_signed_price():
    calls = []
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport(calls, info={"005930": SAMSUNG}), min_interval=0)
    first = await kiwoom.quote("005930")
    await kiwoom.quote("005930")
    await kiwoom.aclose()
    assert (first.price, first.change, first.change_rate, first.source) == (
        Decimal("71900"), Decimal("-600"), Decimal("-0.83"), "rest"
    )
    assert [c[0] for c in calls].count("/oauth2/token") == 1
    assert calls[1][1] == "ka10001" and calls[1][2] == {"stk_cd": "005930"}


async def test_expired_token_is_renewed_once():
    calls = []
    transport = kiwoom_transport(calls, info={"005930": SAMSUNG}, token_codes=[3])  # [8005] inside return_msg
    kiwoom = KiwoomClient("mock", "k", "s", transport=transport, min_interval=0)
    quote = await kiwoom.quote("005930")
    await kiwoom.aclose()
    assert quote.price == Decimal("71900")
    assert [c[0] for c in calls].count("/oauth2/token") == 2


async def test_business_error_raises():
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport([]), min_interval=0)
    with pytest.raises(KiwoomError) as error:
        await kiwoom.quote("999999")
    await kiwoom.aclose()
    assert error.value.code == "2"


async def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr(client_module, "RATE_LIMIT_WAITS", (0, 0, 0))
    hits = {"n": 0}

    def handler(request):
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"return_code": 0, "token": "T"})
        hits["n"] += 1
        if hits["n"] < 3:
            return httpx.Response(429, json={"return_code": 5, "return_msg": "too many"})
        return httpx.Response(200, json={"return_code": 0, **SAMSUNG})

    kiwoom = KiwoomClient("mock", "k", "s", transport=httpx.MockTransport(handler), min_interval=0)
    assert (await kiwoom.quote("005930")).price == Decimal("71900")
    await kiwoom.aclose()


class FakeSocket:
    """Plays the server side: answers LOGIN, then streams the scripted messages."""

    def __init__(self, script):
        self.sent = []
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.script = script

    async def send(self, raw):
        message = json.loads(raw)
        self.sent.append(message)
        if message["trnm"] == "LOGIN":
            await self.incoming.put(json.dumps({"trnm": "LOGIN", "return_code": 0}))
            for item in self.script:
                await self.incoming.put(json.dumps(item))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.incoming.get()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def test_realtime_feed_logs_in_registers_and_stores_ticks():
    calls = []
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport(calls), min_interval=0)
    socket = FakeSocket(
        [
            {"trnm": "PING"},
            {"trnm": "REG", "return_code": 0},
            {"trnm": "REAL", "data": [
                {"type": "0B", "item": "005930", "values": {"10": "+72000", "11": "+500", "12": "+0.70", "20": "093015"}},
                {"type": "0D", "item": "005930", "values": {"41": "72100"}},
            ]},
        ]
    )
    got: list[Quote] = []
    feed = RealtimeFeed(kiwoom, got.append, connect=lambda url, **kw: socket)
    await feed.subscribe(["005930"])
    feed.start()
    for _ in range(100):
        if got:
            break
        await asyncio.sleep(0.01)
    assert feed.is_live("005930") and not feed.is_live("000660")
    await feed.stop()
    await kiwoom.aclose()

    assert [m["trnm"] for m in socket.sent] == ["LOGIN", "REG", "PING"]
    assert socket.sent[0]["token"] == "T1"
    assert socket.sent[1] == {"trnm": "REG", "grp_no": "1", "refresh": "1", "data": [{"item": ["005930"], "type": ["0B"]}]}
    assert [(q.symbol, q.price, q.change_rate, q.source) for q in got] == [
        ("005930", Decimal("72000"), Decimal("0.70"), "realtime")
    ]


async def test_price_service_caches_and_reports_missing():
    calls = []
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport(calls, info={"005930": SAMSUNG}), min_interval=0)
    service = PriceService(kiwoom)
    found, missing = await service.quotes(["005930", "999999", "005930"])
    await service.quotes(["005930"])
    assert set(found) == {"005930"} and missing == ["999999"]
    # One batch call; only the symbol it left out is asked on its own.
    assert [(c[1], c[2]["stk_cd"]) for c in calls if c[1]] == [("ka10095", "005930|999999"), ("ka10001", "999999")]

    # An old price is refetched; if Kiwoom then fails, the old price is still served.
    stale = Quote("005930", Decimal("1"), None, None, datetime.now(timezone.utc) - timedelta(minutes=5), "rest")
    service._store(stale)
    found, _ = await service.quotes(["005930"])
    assert found["005930"].price == Decimal("71900")
    await service.aclose()


async def test_prices_endpoint(client):
    assert (await client.get("/api/v1/prices?symbols=005930", headers=HEADERS)).status_code == 503

    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport([], info={"005930": SAMSUNG}), min_interval=0)
    app.state.prices = PriceService(kiwoom)
    try:
        response = await client.get("/api/v1/prices?symbols=005930,999999", headers=HEADERS)
        assert response.status_code == 200
        body = response.json()
        assert body["missing"] == ["999999"] and body["realtime"] is False
        assert body["quotes"][0]["symbol"] == "005930" and Decimal(body["quotes"][0]["price"]) == Decimal("71900")
        too_many = ",".join(f"{i:06d}" for i in range(51))
        assert (await client.get(f"/api/v1/prices?symbols={too_many}", headers=HEADERS)).status_code == 422
        assert (await client.get("/api/v1/prices?symbols=005930")).status_code == 401
    finally:
        await app.state.prices.aclose()
        app.state.prices = None


async def test_batch_quotes_read_many_symbols_in_one_call():
    calls = []
    info = {"005930": SAMSUNG, "000660": {"cur_prc": "+200,000", "pred_pre": "+1000", "flu_rt": "+0.50"}}
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport(calls, info=info), min_interval=0)
    quotes = await kiwoom.quotes(["005930", "000660"])
    await kiwoom.aclose()
    assert [(q.symbol, q.price, q.change_rate) for q in quotes] == [
        ("005930", Decimal("71900"), Decimal("-0.83")), ("000660", Decimal("200000"), Decimal("0.50"))
    ]
    assert [c[1] for c in calls if c[1]] == ["ka10095"]


async def test_failed_batch_falls_back_to_one_by_one():
    calls = []

    def handler(request):
        api_id = request.headers.get("api-id")
        calls.append(api_id)
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"return_code": 0, "token": "T"})
        if api_id == "ka10095":
            return httpx.Response(200, json={"return_code": 1, "return_msg": "not allowed"})
        return httpx.Response(200, json={"return_code": 0, **SAMSUNG})

    service = PriceService(KiwoomClient("mock", "k", "s", transport=httpx.MockTransport(handler), min_interval=0))
    found, missing = await service.quotes(["005930", "000660"])
    await service.aclose()
    assert set(found) == {"005930", "000660"} and missing == []
    assert calls[1:] == ["ka10095", "ka10001", "ka10001"]


async def test_no_token_gives_up_at_once():
    """When Kiwoom redirects the token request (maintenance), the service stops instead of trying every symbol."""
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(302, headers={"location": "http://api.kiwoom.com/start.html"})

    service = PriceService(KiwoomClient("mock", "k", "s", transport=httpx.MockTransport(handler), min_interval=0))
    found, missing = await service.quotes(["005930", "000660", "035420"])
    await service.aclose()
    assert found == {} and missing == ["005930", "000660", "035420"]
    assert calls == ["/oauth2/token"]


async def test_batch_prices_go_100_symbols_per_call():
    calls = []
    info = {f"{n:06d}": SAMSUNG for n in range(117)}
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport(calls, info=info), min_interval=0)
    found, missing = await PriceService(kiwoom).quotes(sorted(info))
    await kiwoom.aclose()
    assert len(found) == 117 and missing == []
    # Two batch calls (100 + 17), and no symbol asked one by one.
    assert [(c[1], c[2]["stk_cd"].count("|") + 1) for c in calls if c[1]] == [("ka10095", 100), ("ka10095", 17)]
