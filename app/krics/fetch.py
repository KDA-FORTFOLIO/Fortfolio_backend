"""Download KRX's per-stock KRICS classification into a CSV.

Same query the KRX index site's "KRICS 산업분류 > 산업별 종목현황" page runs:
one request per (market, industry group), 2 x 24 = 48 requests.
"""

from __future__ import annotations

import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from app.krics.taxonomy import GROUPS

BASE_URL = "https://index.krx.co.kr"
PAGE_PATH = "/contents/MKD/03/0303/03030304/MKD03030304.jsp"
BLD = "/IDX/03/0303/03030304/mkd03030304_03"
MARKETS = {"STK": "KOSPI", "KSQ": "KOSDAQ"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; krics-sector-fetch)",
    "Referer": BASE_URL + PAGE_PATH,
}
CSV_COLUMNS = ["symbol", "name", "market", "group_code", "classified_on"]
DEFAULT_CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "krics_stocks.csv"


def _get_otp() -> str:
    query = urllib.parse.urlencode({"bld": BLD, "name": "form"})
    request = urllib.request.Request(f"{BASE_URL}/contents/COM/GenerateOTP.jspx?{query}", headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def query_group(market_cd: str, group_code: str, day: date) -> list[dict]:
    """Stocks of one market in one KRICS industry group, as KRX returns them."""
    body = urllib.parse.urlencode(
        {
            "mkt_tp_cd": market_cd,
            "krics_grp_cd": group_code,
            "date": day.strftime("%Y%m%d"),
            "lang": "ko",
            "pagePath": PAGE_PATH,
            "code": _get_otp(),
        }
    ).encode()
    request = urllib.request.Request(
        f"{BASE_URL}/contents/IDX/99/IDX99000001.jspx",
        data=body,
        headers={
            **HEADERS,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read())
    return next(iter(payload.values()), [])


def to_records(rows: list[dict], market_cd: str, group_code: str, day: date) -> list[dict]:
    return [
        {
            "symbol": row["isu_cd"].strip(),
            "name": row["isu_abbr"].strip(),
            "market": MARKETS[market_cd],
            "group_code": group_code,
            "classified_on": day.isoformat(),
        }
        for row in rows
    ]


def latest_trading_day(start: date, max_back: int = 10) -> date:
    """KRX answers with an empty list for holidays and for today before the close."""
    for back in range(max_back):
        day = start - timedelta(days=back)
        if day.weekday() < 5 and query_group("STK", "5030", day):
            return day
    raise RuntimeError(f"KRX returned no KRICS data for the {max_back} days before {start}")


def fetch_all(day: date | None = None, delay: float = 0.3, log=print) -> list[dict]:
    day = day or latest_trading_day(date.today())
    log(f"KRICS classification as of {day}")
    records: dict[str, dict] = {}
    for group in GROUPS:
        for market_cd in MARKETS:
            rows = to_records(query_group(market_cd, group.code, day), market_cd, group.code, day)
            for record in rows:
                if record["symbol"] in records:
                    raise RuntimeError(f"{record['symbol']} is listed in two groups; KRX data changed shape")
                records[record["symbol"]] = record
            log(f"  {group.code} {group.name:<16} {MARKETS[market_cd]:<6} {len(rows):>4}")
            time.sleep(delay)
    return sorted(records.values(), key=lambda r: r["symbol"])


def write_csv(records: list[dict], path: Path = DEFAULT_CSV_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(records)
