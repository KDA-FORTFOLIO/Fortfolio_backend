"""Build app/data/financials.json: yearly key accounts per listed stock from DART (2026-12-09).

Input is the raw answer of DART's 다중회사 주요계정 API (fnlttMultiAcnt, annual reports, reprt_code 11011),
one JSON object per line with a "list" of account rows, as saved under the project's stress_test/data/dart/.
Per stock and business year the consolidated statement (CFS, 연결) is used when there is one, else the separate
one (OFS, 별도). A year missing from its own report is filled from the next year's report (its 전기 column).
Amounts are kept in millions of won (백만원), rounded; only KRW statements of stocks in the KRICS master are kept.

    analysis/.venv/Scripts/python.exe analysis/scripts/build_financials.py --dart <multi.jsonl> [--out app/data/financials.json]
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KRICS_PATH = ROOT / "app" / "data" / "krics_stocks.csv"
OUT_PATH = ROOT / "app" / "data" / "financials.json"

# DART account name -> field. 당기순이익(손실) shows up twice per statement with the same amount.
ACCOUNTS = {
    ("IS", "매출액"): "revenue",
    ("IS", "영업이익"): "operating_income",
    ("IS", "법인세차감전 순이익"): "pretax_income",
    ("IS", "당기순이익(손실)"): "net_income",
    ("BS", "유동자산"): "current_assets",
    ("BS", "자산총계"): "assets",
    ("BS", "유동부채"): "current_liabilities",
    ("BS", "부채총계"): "liabilities",
    ("BS", "자본금"): "capital_stock",
    ("BS", "이익잉여금"): "retained_earnings",
    ("BS", "자본총계"): "equity",
}
FIELDS = list(dict.fromkeys(ACCOUNTS.values()))


def amount(text: str | None) -> int | None:
    """'1,234,567,890' won -> 1,235 (millions); '-' or empty -> None."""
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return round(int(text) / 1_000_000)
    except ValueError:
        return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dart", required=True, type=Path, help="multi.jsonl (fnlttMultiAcnt answers)")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    args = parser.parse_args()

    with KRICS_PATH.open(encoding="utf-8") as f:
        listed = {row["symbol"] for row in csv.DictReader(f)}

    # (stock, year, fs_div) -> field -> (amount, from_own_report)
    found: dict[tuple[str, int, str], dict[str, tuple[int, bool]]] = defaultdict(dict)
    with args.dart.open(encoding="utf-8") as f:
        for line in f:
            for row in json.loads(line).get("list") or []:
                field = ACCOUNTS.get((row.get("sj_div"), row.get("account_nm")))
                stock = row.get("stock_code") or ""
                if field is None or stock not in listed or row.get("currency", "KRW") != "KRW":
                    continue
                year, fs = int(row["bsns_year"]), row["fs_div"]
                for y, column, own in ((year, "thstrm_amount", True), (year - 1, "frmtrm_amount", False)):
                    value = amount(row.get(column))
                    cell = found[(stock, y, fs)]
                    if value is not None and (field not in cell or (own and not cell[field][1])):
                        cell[field] = (value, own)

    stocks: dict[str, dict] = defaultdict(lambda: {"years": [], "fs": [], "rows": []})
    for stock, year in sorted({(s, y) for s, y, _ in found}):
        fs = "CFS" if found.get((stock, year, "CFS")) else "OFS"
        cell = found[(stock, year, fs)]
        if not any(k in cell for k in ("revenue", "assets", "net_income")):
            continue
        entry = stocks[stock]
        entry["years"].append(year)
        entry["fs"].append("연결" if fs == "CFS" else "별도")
        entry["rows"].append([cell[k][0] if k in cell else None for k in FIELDS])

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
