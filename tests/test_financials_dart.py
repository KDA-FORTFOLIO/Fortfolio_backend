"""Stock pages fetch a newer annual report from DART when one may be out, store it, and fall back to the file."""

import io
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.db.models import FinancialCheck
from app.db.session import get_db
from app.integrations.dart.client import DartClient, DartError
from app.main import app
from app.services import financials
from tests.test_stocks import ME, seed_stocks

pytestmark = pytest.mark.anyio

CORPS = {"005930": "00126380", "247540": "01160363"}  # 000660 left out: DART "does not know" it
# One report: (sj_div, account, this year, last year, the year before) in won.
ACCOUNTS_2026 = [
    ("BS", "유동자산", 300e12, 250e12, 200e12),
    ("BS", "자산총계", 600e12, 500e12, 450e12),
    ("BS", "유동부채", 100e12, 90e12, 80e12),
    ("BS", "부채총계", 120e12, 110e12, 100e12),
    ("BS", "자본금", 1e12, 1e12, 1e12),
    ("BS", "이익잉여금", 400e12, 350e12, 300e12),
    ("BS", "자본총계", 480e12, 390e12, 350e12),
    ("IS", "매출액", 400e12, 350e12, 300e12),
    ("IS", "영업이익", 60e12, 40e12, 30e12),
    ("IS", "법인세차감전 순이익", 62e12, 41e12, 31e12),
    ("IS", "당기순이익(손실)", 50e12, 33e12, 25e12),
]


def won(value: float) -> str:
    return f"{int(value):,}"


def corp_zip() -> bytes:
    rows = "".join(
        f"<list><corp_code>{c}</corp_code><corp_name>회사{s}</corp_name><stock_code>{s}</stock_code></list>"
        for s, c in CORPS.items()
    ) + "<list><corp_code>00000001</corp_code><corp_name>비상장</corp_name><stock_code> </stock_code></list>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", f'<?xml version="1.0" encoding="UTF-8"?><result>{rows}</result>')
    return buffer.getvalue()


def dart_transport(calls: list, *, status: str = "000"):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rsplit("/", 1)[-1]
        params = request.url.params
        calls.append((path, params.get("bsns_year")))
        if path == "corpCode.xml":
            return httpx.Response(200, content=corp_zip(), headers={"content-type": "application/x-msdownload"})
        if status != "000":
            return httpx.Response(200, json={"status": status, "message": "사용한도를 초과하였습니다."})
        if params["corp_code"] != "00126380" or params["bsns_year"] != "2026":
            return httpx.Response(200, json={"status": "013", "message": "조회된 데이타가 없습니다."})
        rows = [
            {"rcept_no": "20270310000001", "bsns_year": "2026", "stock_code": "005930", "fs_div": fs, "sj_div": sj,
             "account_nm": name, "thstrm_amount": won(now), "frmtrm_amount": won(last), "bfefrmtrm_amount": won(before),
             "currency": "KRW"}
            for fs in ("CFS", "OFS") for sj, name, now, last, before in ACCOUNTS_2026
        ]
        return httpx.Response(200, json={"status": "000", "message": "정상", "list": rows})

    return httpx.MockTransport(handler)


@pytest.fixture
def clock(monkeypatch):
    """financials._now, set by the test."""
    now = {"t": datetime(2027, 4, 1, 3, tzinfo=timezone.utc)}
    monkeypatch.setattr(financials, "_now", lambda: now["t"])
    return now


async def info(client, symbol="005930"):
    return (await client.get(f"/api/v1/stocks/{symbol}/info", headers=ME)).json()


async def test_newer_report_is_fetched_once_and_wins_over_the_file(client, clock):
    db, sessions = await seed_stocks()
    await sessions.aclose()
    calls = []
    app.state.dart = DartClient("key", transport=dart_transport(calls))
    try:
        body = await info(client)
        again = await info(client)
        sk = await info(client, "000660")  # not in DART's list, which was loaded minutes ago
    finally:
        await app.state.dart.aclose()
        app.state.dart = None

    assert calls == [("corpCode.xml", None), ("fnlttSinglAcnt.json", "2026")]  # nothing more for the 2nd and 3rd page
    years = {y["year"]: y for y in body["financials"]}
    assert min(years) == 2014 and max(years) == 2026  # file years kept, DART's added
    assert years[2026]["revenue"] == 400_000_000 and years[2026]["statement"] == "연결"
    assert years[2025]["revenue"] == 350_000_000  # the server's copy of 2025 beats the file's
    assert years[2026]["debt_ratio"] == 25.0
    assert again["financials"] == body["financials"]
    assert sk["financials"] and max(y["year"] for y in sk["financials"]) == 2025  # file only

    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    assert (await db.get(FinancialCheck, "005930")).status == "ok"
    assert (await db.get(FinancialCheck, "000660")).status == "no_corp"
    await sessions.aclose()


async def test_dart_error_falls_back_to_the_file_and_retries_later(client, clock):
    await (await seed_stocks())[1].aclose()
    calls = []
    app.state.dart = DartClient("key", transport=dart_transport(calls, status="020"))
    try:
        body = await info(client)
        await info(client)  # asked a minute ago: no call
        clock["t"] += timedelta(hours=2)
        await info(client)
    finally:
        await app.state.dart.aclose()
        app.state.dart = None
    assert max(y["year"] for y in body["financials"]) == 2025
    assert [c for c in calls if c[0] == "fnlttSinglAcnt.json"] == [("fnlttSinglAcnt.json", "2026")] * 2


def test_year_to_fetch():
    kst = timezone(timedelta(hours=9))
    feb, april, july = (datetime(2027, m, 10, tzinfo=kst) for m in (2, 4, 7))
    assert financials.year_to_fetch(2025, None, feb) is None  # 2026's reports come from March
    assert financials.year_to_fetch(2024, None, feb) == 2025
    assert financials.year_to_fetch(2025, None, april) == 2026
    assert financials.year_to_fetch(None, None, april) == 2026
    asked = lambda when, status="no_data": FinancialCheck(symbol="x", checked_at=when, latest_year=None, status=status)  # noqa: E731
    assert financials.year_to_fetch(2025, asked(april - timedelta(hours=12)), april) is None
    assert financials.year_to_fetch(2025, asked(april - timedelta(days=2)), april) == 2026
    assert financials.year_to_fetch(2025, asked(july - timedelta(days=3)), july) is None  # weekly after May
    assert financials.year_to_fetch(2025, asked(april - timedelta(hours=2), "error"), april) == 2026
    assert financials.year_to_fetch(2025, asked((april - timedelta(hours=12)).replace(tzinfo=None)), april) is None


async def test_dart_errors_never_carry_the_key():
    def fail(request: httpx.Request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    dart = DartClient("SECRET-KEY", transport=httpx.MockTransport(fail))
    with pytest.raises(DartError) as error:
        await dart.key_accounts("00126380", 2026)
    await dart.aclose()
    assert "SECRET" not in str(error.value) and error.value.__cause__ is None


def test_collect_prefers_own_report_and_consolidated():
    row = dict(stock_code="000001", sj_div="IS", account_nm="매출액", currency="KRW")
    rows = [
        {**row, "bsns_year": "2025", "fs_div": "OFS", "rcept_no": "a", "thstrm_amount": "9,000,000", "frmtrm_amount": "8,000,000"},
        {**row, "bsns_year": "2026", "fs_div": "OFS", "rcept_no": "b", "thstrm_amount": "7,000,000", "frmtrm_amount": "6,000,000",
         "bfefrmtrm_amount": "5,000,000"},
        {**row, "bsns_year": "2026", "fs_div": "CFS", "rcept_no": "b", "thstrm_amount": "11,000,000"},
        {**row, "bsns_year": "2026", "fs_div": "CFS", "rcept_no": "b", "account_nm": "총포괄손익", "thstrm_amount": "1"},
        {**row, "bsns_year": "2026", "fs_div": "OFS", "rcept_no": "b", "currency": "USD", "thstrm_amount": "1"},
    ]
    found = financials.collect(rows)
    assert {y: (a.statement, a.revenue, r) for (_, y), (a, r) in found.items()} == {
        2024: ("별도", 8, "a"), 2025: ("별도", 9, "a"), 2026: ("연결", 11, "b"),  # 2024: 전기 beats 전전기
    }
