import importlib.util
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import KricsSector, Stock
from app.krics.fetch import to_records
from app.krics.load import DEFAULT_OVERRIDES_PATH, load_stocks, read_rows
from app.krics.taxonomy import ALL, GROUPS, OWN, SECTORS, sector_of

pytestmark = pytest.mark.anyio

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0002_krics_stocks.py"


def test_taxonomy_shape():
    assert len(SECTORS) == 9 and len(GROUPS) == 24
    sector_codes = {s.code for s in SECTORS}
    assert all(g.parent_code in sector_codes and g.code[:2] == g.parent_code for g in GROUPS)
    assert len({e.slug for e in ALL}) == len(ALL)
    assert sector_of("5030") == "50"
    with pytest.raises(ValueError):
        sector_of("50")


def test_migration_seed_matches_taxonomy():
    spec = importlib.util.spec_from_file_location("m0002", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert [tuple(e) for e in ALL] == module.KRICS_ROWS


def test_market_sector_is_ours_and_seeded():
    """The market sector (whole-market ETFs) is not KRICS: out of the KRX fetch, in migration 0007."""
    spec = importlib.util.spec_from_file_location("m0007", MIGRATION.with_name("0007_market_sector.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert [tuple(e) for e in OWN] == module.OWN_ROWS
    assert sector_of("0010") == "00" and not {e.code for e in OWN} & {e.code for e in ALL}
    assert len({e.slug for e in ALL + OWN}) == len(ALL + OWN)


def test_to_records_maps_market():
    rows = [{"isu_cd": "005930", "isu_abbr": "삼성전자 ", "prsnt_prc": "1"}]
    assert to_records(rows, "STK", "5030", date(2026, 12, 2)) == [
        {"symbol": "005930", "name": "삼성전자", "market": "KOSPI", "group_code": "5030", "classified_on": "2026-12-02"}
    ]


def test_overrides_file_is_valid():
    read_rows(DEFAULT_OVERRIDES_PATH, "manual")


def test_every_master_etf_has_a_bundle_model():
    """An ETF with no entry of its own would take the whole-market move and single-stock noise."""
    from app.stress.bundle import get_bundle

    bundle = get_bundle()
    etfs = [row for row in read_rows(DEFAULT_OVERRIDES_PATH, "manual") if row["market"] == "ETF"]
    assert etfs
    for row in etfs:
        model = bundle.stocks[row["symbol"]]
        assert model.etf and model.beta == 1.0 and model.cell.startswith(row["group_code"]), row["symbol"]
        assert model.sigma < bundle.market_fallback.sigma, row["symbol"]


def test_read_rows_rejects_unknown_group(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("symbol,name,market,group_code,classified_on\n005930,삼성전자,KOSPI,9999,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="bad.csv:2"):
        read_rows(path, "krx")


async def test_load_upserts_and_manual_wins(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        session.add_all(KricsSector(**e._asdict()) for e in ALL)
        await session.commit()

    header = "symbol,name,market,group_code,classified_on\n"
    krx = tmp_path / "krics.csv"
    krx.write_text(
        header + "005930,삼성전자,KOSPI,5030,2026-12-02\n068270,셀트리온,KOSPI,8020,2026-12-02\n"
        "000001,상장폐지예정,KOSDAQ,2010,2026-12-02\n",
        encoding="utf-8",
    )
    manual = tmp_path / "manual.csv"
    manual.write_text(header + "PFE,화이자,NYSE,8020,\n068270,셀트리온,KOSPI,8010,\n", encoding="utf-8")

    async with sessions() as session:
        first = await load_stocks(session, krx, manual)
    assert first == {"total": 4, "manual": 2, "inserted": 4, "updated": 0, "pruned": 0}

    krx.write_text(header + "005930,삼성전자,KOSPI,5030,2026-12-02\n068270,셀트리온,KOSPI,8020,2026-12-02\n", encoding="utf-8")
    async with sessions() as session:
        second = await load_stocks(session, krx, manual, prune=True)
    assert second == {"total": 3, "manual": 2, "inserted": 0, "updated": 0, "pruned": 1}

    async with sessions() as session:
        stocks = {s.symbol: s for s in (await session.scalars(select(Stock))).unique()}
    assert set(stocks) == {"005930", "068270", "PFE"}
    assert (stocks["005930"].sector.name, stocks["005930"].group.name) == ("정보기술", "반도체 및 디스플레이")
    assert (stocks["068270"].group_code, stocks["068270"].source) == ("8010", "manual")
    assert stocks["PFE"].group.slug == "pharma_bio"

    # A manual row taken out of the overrides file is pruned; 068270 falls back to KRX.
    manual.write_text(header, encoding="utf-8")
    async with sessions() as session:
        third = await load_stocks(session, krx, manual, prune=True)
    assert third == {"total": 2, "manual": 0, "inserted": 0, "updated": 1, "pruned": 1}
    async with sessions() as session:
        stocks = {s.symbol: s for s in (await session.scalars(select(Stock))).unique()}
    assert set(stocks) == {"005930", "068270"}
    assert (stocks["068270"].group_code, stocks["068270"].source) == ("8020", "krx")
    await engine.dispose()
