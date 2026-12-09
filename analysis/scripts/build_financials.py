"""Build app/data/financials.json: yearly key accounts per listed stock from DART (2026-12-09).

Input is the raw answer of DART's 다중회사 주요계정 API (fnlttMultiAcnt, annual reports, reprt_code 11011),
one JSON object per line with a "list" of account rows, as saved under the project's stress_test/data/dart/.
The rules (연결 first, a year's own report first, amounts in 백만원) are app.services.financials.collect, the same
the server uses for what it fetches itself; this file only seeds the years before the server started fetching.
A year missing from its own report is filled from the next year's report (its 전기 column).
Only stocks in the KRICS master are kept.

    .venv/Scripts/python.exe analysis/scripts/build_financials.py --dart <multi.jsonl> [--out app/data/financials.json]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.services.financials import FIELDS, collect  # noqa: E402

KRICS_PATH = ROOT / "app" / "data" / "krics_stocks.csv"
OUT_PATH = ROOT / "app" / "data" / "financials.json"


def rows(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            yield from json.loads(line).get("list") or []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dart", required=True, type=Path, help="multi.jsonl (fnlttMultiAcnt answers)")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    args = parser.parse_args()

    with KRICS_PATH.open(encoding="utf-8") as f:
        listed = {row["symbol"] for row in csv.DictReader(f)}

    stocks: dict[str, dict] = defaultdict(lambda: {"years": [], "fs": [], "rows": []})
    for (stock, year), (accounts, _) in collect(rows(args.dart), columns=2).items():
        if stock not in listed:
            continue
        entry = stocks[stock]
        entry["years"].append(year)
        entry["fs"].append(accounts.statement)
        entry["rows"].append([getattr(accounts, k) for k in FIELDS])

    out = {
        "_readme": "DART 다중회사 주요계정(사업보고서, 연간). 금액 단위 백만원. 연결 재무제표가 있으면 연결, 없으면 별도. "
                   "rows[i]는 years[i] 연도의 fields 순서 값. analysis/scripts/build_financials.py로 만듦.",
        "source": "DART OpenAPI fnlttMultiAcnt (reprt_code 11011)",
        "unit": "백만원",
        "fields": FIELDS,
        "stocks": dict(sorted(stocks.items())),
    }
    args.out.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    years = [y for e in stocks.values() for y in e["years"]]
    print(f"{len(stocks)} stocks, years {min(years)}-{max(years)}, {args.out.stat().st_size / 1e6:.1f} MB -> {args.out}")


if __name__ == "__main__":
    main()
