import json
from decimal import Decimal

import httpx
import pytest

from app.db.models import KricsSector, Stock
from app.db.session import get_db
from app.integrations.kiwoom.client import KiwoomClient
from app.main import app
from app.prices import PriceService
from app.services import market_cap
from tests.test_api import seed_village

pytestmark = pytest.mark.anyio

ME = {"X-Debug-User-ID": "me"}

LISTS = {
    "0": [
        {"code": "005930", "name": "삼성전자", "listCount": "0000005846278608", "lastPrice": "00201000"},
        {"code": "005380", "name": "현대차", "listCount": "0000000204757766", "lastPrice": "00250000"},
    ],
    "10": [{"code": "247540", "name": "에코프로비엠", "listCount": "0000000097801344", "lastPrice": "00150000"}],
}
INFO = {  # ka10001 as Kiwoom sent it for 파두 (2026-12-09), code changed to the seeded stock
    "stk_cd": "005930", "stk_nm": "삼성전자", "flo_stk": "50064", "mac": "15845", "for_exh_rt": "+26.00",
    "per": "", "eps": "-1530", "roe": "-131.1", "pbr": "81.00", "bps": "391", "dstr_rt": "82.7",
    "250hgst": "+129400", "250lwst": "-21200", "250hgst_pric_dt": "20260522", "250lwst_pric_dt": "20251218",
    "cur_prc": "-31650", "pred_pre": "-250", "flu_rt": "-0.78",
}
MINUTES = [  # newest first, as Kiwoom sends them
    {"cntr_tm": "20261204153100", "open_pric": "-189600", "high_pric": "-189700", "low_pric": "-189500", "cur_prc": "-189600", "trde_qty": "272"},
    {"cntr_tm": "20261204153000", "open_pric": "+190000", "high_pric": "+190100", "low_pric": "-189400", "cur_prc": "-189500", "trde_qty": "1000"},
]


def transport(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        api_id = request.headers.get("api-id")
        calls.append(api_id)
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"return_code": 0, "token": "T", "expires_dt": "29991231235959"})
        if api_id == "ka10099":
            return httpx.Response(200, json={"return_code": 0, "list": LISTS[body["mrkt_tp"]]})
        if api_id == "ka10001" and body["stk_cd"] == "005930":
            return httpx.Response(200, json={"return_code": 0, **INFO})
        if api_id == "ka10080" and body["stk_cd"] == "005930":
            return httpx.Response(200, json={"return_code": 0, "stk_min_pole_chart_qry": MINUTES})
        return httpx.Response(200, json={"return_code": 2, "return_msg": "no such stock"})

    return httpx.MockTransport(handler)


async def seed_stocks():
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    db.add_all([
        KricsSector(code="50", level=1, name="IT", slug="it", parent_code=None),
        KricsSector(code="5030", level=2, name="반도체", slug="semis", parent_code="50"),
        KricsSector(code="30", level=1, name="산업재", slug="industrials", parent_code=None),
        KricsSector(code="3010", level=2, name="자동차", slug="autos", parent_code="30"),
        Stock(symbol="005930", name="삼성전자", market="KOSPI", sector_code="50", group_code="5030", source="krx"),
        Stock(symbol="000660", name="SK하이닉스", market="KOSPI", sector_code="50", group_code="5030", source="krx"),
        Stock(symbol="005380", name="현대차", market="KOSPI", sector_code="30", group_code="3010", source="krx"),
        Stock(symbol="247540", name="에코프로비엠", market="KOSDAQ", sector_code="50", group_code="5030", source="krx"),
    ])
    await db.commit()
    return db, sessions


async def test_market_cap_refresh_and_search(client):
    db, sessions = await seed_stocks()
    kiwoom = KiwoomClient("mock", "k", "s", transport=transport([]), min_interval=0)
    assert await market_cap.is_stale(db)
    assert await market_cap.refresh(kiwoom, db) == 3  # SK하이닉스 is missing from the lists
    assert not await market_cap.is_stale(db)
    assert (await db.get(Stock, "005380")).last_price == 250000
    await kiwoom.aclose()
    await sessions.aclose()

    it = (await client.get("/api/v1/stocks?sector_code=50", headers=ME)).json()
    assert [s["symbol"] for s in it] == ["005930", "247540", "000660"]  # by market cap, unknown last
    assert it[0]["market_cap"] == 5846278608 * 201000 and it[0]["group_name"] == "반도체"
    assert it[2]["market_cap"] is None

    assert [s["name"] for s in (await client.get("/api/v1/stocks?q=sk", headers=ME)).json()] == ["SK하이닉스"]
    assert [s["symbol"] for s in (await client.get("/api/v1/stocks?q=0053", headers=ME)).json()] == ["005380"]
    assert (await client.get("/api/v1/stocks?q=%25", headers=ME)).json() == []  # % is literal
    assert len((await client.get("/api/v1/stocks?limit=2", headers=ME)).json()) == 2
    every = [s["symbol"] for s in (await client.get("/api/v1/stocks?limit=100", headers=ME)).json()]
    pages = [s["symbol"] for o in range(0, len(every), 2) for s in (await client.get(f"/api/v1/stocks?limit=2&offset={o}", headers=ME)).json()]
    assert pages == every
    group = (await client.get("/api/v1/stocks?group_code=5030&limit=100", headers=ME)).json()
    assert group and {s["group_code"] for s in group} == {"5030"}


async def test_popular_stock_sort_counts_villages_before_pagination(client):
    db, sessions = await seed_stocks()
    samsung = await db.get(Stock, "005930")
    samsung.market_cap = 10_000_000
    await db.commit()
    await sessions.aclose()
    await seed_village("first", [("000660", "SK하이닉스", 1, 70000)])
    await seed_village("second", [("000660", "SK하이닉스", 2, 70000), ("005930", "삼성전자", 20, 70000)])

    path = "/api/v1/stocks?sector_code=50&limit=1"
    by_cap = (await client.get(path, headers=ME)).json()
    popular = (await client.get(path + "&sort=popular", headers=ME)).json()
    next_popular = (await client.get(path + "&sort=popular&offset=1", headers=ME)).json()
    assert [(row["symbol"], row["holders"]) for row in by_cap] == [("005930", 1)]
    assert [(row["symbol"], row["holders"]) for row in popular] == [("000660", 2)]
    assert [row["symbol"] for row in next_popular] == ["005930"]


async def test_chart_oldest_first_and_cached(client):
    calls = []
    app.state.prices = PriceService(KiwoomClient("mock", "k", "s", transport=transport(calls), min_interval=0))
    try:
        body = (await client.get("/api/v1/charts/005930?interval=minute", headers=ME)).json()
        await client.get("/api/v1/charts/005930", headers=ME)
        missing = await client.get("/api/v1/charts/999999?interval=minute", headers=ME)
    finally:
        await app.state.prices.aclose()
        app.state.prices = None
    assert [c["time"] for c in body["candles"]] == ["2026-12-04T15:30:00+09:00", "2026-12-04T15:31:00+09:00"]
    first = body["candles"][0]
    assert [Decimal(first[k]) for k in ("open", "high", "low", "close", "volume")] == [190000, 190100, 189400, 189500, 1000]
    assert calls.count("ka10080") == 2  # the second 005930 request came from the cache
    assert missing.status_code == 502
    assert (await client.get("/api/v1/charts/005930", headers=ME)).status_code == 503  # no Kiwoom keys


async def test_stock_info_financials_indicators_and_peers(client):
    db, sessions = await seed_stocks()
    (await db.get(Stock, "000660")).market_cap = 2
    (await db.get(Stock, "247540")).market_cap = 1
    await db.commit()
    await sessions.aclose()

    calls = []
    app.state.prices = PriceService(KiwoomClient("mock", "k", "s", transport=transport(calls), min_interval=0))
    try:
        body = (await client.get("/api/v1/stocks/005930/info", headers=ME)).json()
        await client.get("/api/v1/stocks/005930/info", headers=ME)
    finally:
        await app.state.prices.aclose()
        app.state.prices = None
    assert calls.count("ka10001") == 1  # the second request came from the cache

    years = body["financials"]
    assert body["unit"] == "백만원" and years == sorted(years, key=lambda y: y["year"])
    latest = next(y for y in years if y["year"] == 2025)
    assert latest["statement"] == "연결" and latest["revenue"] == 333_605_938  # DART 2025 사업보고서
    assert latest["debt_ratio"] == round(latest["liabilities"] / latest["equity"] * 100, 1)

    info = body["indicators"]
    assert info["per"] is None and Decimal(info["pbr"]) == Decimal("81.00") and Decimal(info["roe"]) == Decimal("-131.1")
    assert info["market_cap"] == 15845 * 100_000_000 and info["listed_shares"] == 50_064_000
    assert Decimal(info["high_250"]) == 129400 and Decimal(info["low_250"]) == 21200 and info["low_250_date"] == "2025-12-18"

    assert [p["symbol"] for p in body["peers"]] == ["000660", "247540"]  # same group, by market cap, itself left out
    assert body["peers"][0]["latest"]["year"] >= 2024

    without_kiwoom = (await client.get("/api/v1/stocks/005930/info", headers=ME)).json()
    assert without_kiwoom["indicators"] is None and without_kiwoom["financials"] == years
    assert (await client.get("/api/v1/stocks/999999/info", headers=ME)).status_code == 404


def test_financial_ratios():
    from app.services.financials import FinancialYear

    fadu = FinancialYear(2025, "연결", 92419, -65470, -75672, -76218, 96118, 122427, 90068, 102633, 4949, -217132, 19794)
    assert fadu.debt_ratio == 518.5 and fadu.operating_margin == -70.8 and fadu.current_ratio == 106.7
    broke = FinancialYear(2025, "별도", 0, -1, -1, -1, 1, 1, 1, 2, 1, -5, -1)
    assert broke.debt_ratio is None and broke.operating_margin is None
