"""KRICS sector data: fetch from KRX into a CSV, then load it into the database.

    python -m app.krics fetch [--date 2026-12-02] [--out app/data/krics_stocks.csv]
    python -m app.krics load [--prune]

fetch needs internet access to index.krx.co.kr; load needs DATABASE_URL and
`alembic upgrade head` (migration 0002 creates the tables and the 33 KRICS rows).
KRX reclassifies every April: fetch, review the CSV diff in a PR, then load.
"""

import argparse
import asyncio
from collections import Counter
from datetime import date
from pathlib import Path

from app.krics.fetch import DEFAULT_CSV_PATH, fetch_all, write_csv
from app.krics.taxonomy import ALL


def run_fetch(args: argparse.Namespace) -> None:
    records = fetch_all(date.fromisoformat(args.date) if args.date else None)
    write_csv(records, Path(args.out))
    names = {entry.code: entry.name for entry in ALL}
    by_sector = Counter(r["group_code"][:2] for r in records)
    print(f"\n{len(records)} stocks -> {args.out}")
    for code, count in sorted(by_sector.items()):
        print(f"  {code} {names[code]:<10} {count:>5}")


async def run_load(args: argparse.Namespace) -> None:
    from app.db.session import SessionLocal, engine
    from app.krics.load import load_stocks

    async with SessionLocal() as session:
        result = await load_stocks(session, Path(args.csv), prune=args.prune)
    await engine.dispose()
    print(result)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.krics")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="download KRX classification into a CSV")
    fetch.add_argument("--date", help="YYYY-MM-DD; default: latest trading day with data")
    fetch.add_argument("--out", default=str(DEFAULT_CSV_PATH))
    load = commands.add_parser("load", help="upsert the CSV and manual overrides into stocks")
    load.add_argument("--csv", default=str(DEFAULT_CSV_PATH))
    load.add_argument("--prune", action="store_true", help="delete KRX stocks no longer in the CSV")
    args = parser.parse_args()
    if args.command == "fetch":
        run_fetch(args)
    else:
        asyncio.run(run_load(args))


if __name__ == "__main__":
    main()
