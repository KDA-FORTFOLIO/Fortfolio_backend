from decimal import Decimal

import pytest

from app.api.routes.quests import quest_defs
from app.db.models import Attack, KricsSector, QuestProgress, Stock
from app.db.models.game import utc_now
from app.db.session import get_db
from app.integrations.kiwoom.client import KiwoomClient
from app.main import app
from app.prices import PriceService
from app.services import subquests
from app.services.economy import add_cash
from app.services.financials import FinancialYear
from tests.test_prices import kiwoom_transport

pytestmark = pytest.mark.anyio

ME = {"X-Debug-User-ID": "me"}
# symbol: name, previous close, live price, market cap. 현대차 is bronze at close but left the band live.
STOCKS = {
    "005380": ("현대차", 25_000, "+31,000", None),
    "000660": ("SK하이닉스", 20_000, "+20,500", None),
    "035720": ("카카오", 40_000, "+41,000", None),
    "005930": ("삼성전자", 71_000, "-71,900", 400 * 10**12),
    "373220": ("LG에너지솔루션", 400_000, "+900,000", None),
}
SAMSUNG_INFO = {"per": "10.5", "pbr": "1.20", "roe": "12.0"}  # ka10001 figures


async def _db():
    sessions = app.dependency_overrides[get_db]()
    return await anext(sessions), sessions


@pytest.fixture
async def market(client):
    db, sessions = await _db()
    db.add_all([KricsSector(code="50", level=1, name="IT", slug="it"), KricsSector(code="5030", level=2, name="반도체", slug="semis", parent_code="50")])
    db.add_all([
        Stock(symbol=s, name=n, market="KOSPI", sector_code="50", group_code="5030", source="krx", last_price=close, market_cap=cap)
        for s, (n, close, _, cap) in STOCKS.items()
    ])
    await db.commit()
    await sessions.aclose()
    info = {s: {"cur_prc": live, "pred_pre": "0", "flu_rt": "0", "stk_nm": n} for s, (n, _, live, _) in STOCKS.items()}
    info["005930"] |= SAMSUNG_INFO
    app.state.prices = PriceService(KiwoomClient("mock", "k", "s", transport=kiwoom_transport([], info=info), min_interval=0))
    yield
    await app.state.prices.aclose()
    app.state.prices = None


async def done_tasks(owner_id: str, *stages: int) -> None:
    db, sessions = await _db()
    await subquests._mark(db, owner_id, {subquests.task_code(s, t.key) for s in stages for t in subquests.TASKS[s]})
    await db.commit()
    await sessions.aclose()


async def attacked(owner_id: str, stars: int) -> None:
    db, sessions = await _db()
    db.add(Attack(attacker_id=owner_id, defender_id="you", portfolio_synced_at=utc_now(), base_value=1,
                  weighted_return_pct=0, equal_weight_return_pct=0, stars=stars))
    await db.commit()
    await sessions.aclose()


def year(y: int, **values) -> FinancialYear:
    fields = ("revenue", "operating_income", "pretax_income", "net_income", "current_assets", "assets",
              "current_liabilities", "liabilities", "capital_stock", "retained_earnings", "equity")
    return FinancialYear(year=y, statement="연결", **{f: values.get(f) for f in fields})


async def test_six_stages_of_five_tasks_and_price_bands(client):
    stages = (await client.get("/api/v1/subquests", headers=ME)).json()
    assert [(s["stage"], s["tier"]) for s in stages] == list(enumerate(["bronze", "silver", "gold", "platinum", "diamond", "master"], 1))
    assert all([t["key"] for t in s["tasks"]] == ["adventure", "battle", "shop1", "shop2", "village"] for s in stages)
    assert (Decimal(stages[0]["min_price"]), stages[-1]["max_price"]) == (10_000, None)  # 영웅 has no ceiling
    assert [Decimal(s["max_price"]) + 1 for s in stages[:-1]] == [Decimal(s["min_price"]) for s in stages[1:]]
    assert not any(s["cleared"] or s["box"] or any(t["done"] for t in s["tasks"]) for s in stages)


def test_task_rules():
    assert subquests._run([3, 3, 1, 3, 3, 3], 3, 3) and not subquests._run([3, 3, 1, 3, 3], 3, 3)
    assert subquests._run([0, 2], 2, 1) and not subquests._run([1, 1], 2, 1)

    def bought(years=(), **figures):
        return subquests.Bought(**({"market_cap": None, "per": None, "pbr": None, "roe": None} | figures),
                                years=list(years), top_cap_in_group=False, top_margin_in_group=False)

    rising = [year(2021 + i, revenue=r) for i, r in enumerate([1, 2, 3, 4])]
    assert subquests._revenue_up_3_years(bought(rising))
    assert not subquests._revenue_up_3_years(bought(rising[1:]))  # three years are only two rises
    gap = [year(2019, operating_income=1), year(2022, operating_income=1), year(2023, operating_income=1)]
    assert not subquests._operating_profit_3_years(bought(gap))  # not three years in a row
    assert subquests._operating_profit_3_years(bought([year(2021 + i, operating_income=1) for i in range(3)]))
    assert not subquests._per_at_most(bought(per=Decimal("-3")), 15)
    assert subquests._debt_at_most(bought([year(2023, liabilities=90, equity=100)]), 100)
    assert not subquests._debt_at_most(bought([year(2023, liabilities=90, equity=-5)]), 100)


async def test_buying_marks_shop_tasks_and_the_village_counts_after(client, market):
    db, sessions = await _db()
    add_cash(db, "me", Decimal(10_000_000), "seed_grant")
    await db.commit()
    await sessions.aclose()
    bought = await client.post("/api/v1/orders", json={"symbol": "005930", "side": "buy", "quantity": 1}, headers=ME)
    assert bought.status_code == 201

    done = {(s["stage"], t["key"]) for s in (await client.get("/api/v1/subquests", headers=ME)).json() for t in s["tasks"] if t["done"]}
    # Kiwoom: 1조 이상, PER 10.5. The purchase also meets later stages' rules, but only the current stage counts.
    assert done == {(1, "shop1"), (1, "shop2")}

    assert (await client.post("/api/v1/orders", json={"symbol": "000660", "side": "buy", "quantity": 1}, headers=ME)).status_code == 201
    stage_1 = (await client.get("/api/v1/subquests", headers=ME)).json()[0]
    assert [t["key"] for t in stage_1["tasks"] if not t["done"]] == ["adventure", "battle"]
    assert not stage_1["cleared"]


async def test_open_cleared_boxes_once(client, market):
    assert (await client.post("/api/v1/subquests/1/open", headers=ME)).status_code == 409  # not cleared
    await done_tasks("me", 1, 2)
    assert (await client.post("/api/v1/subquests/7/open", headers=ME)).status_code == 404
    assert (await client.post("/api/v1/subquests/2/open", headers=ME)).status_code == 409  # stage 1 comes first

    opened = (await client.post("/api/v1/subquests/1/open", headers=ME)).json()
    assert opened["cleared"] and opened["box"]["symbol"] == "000660"  # 현대차 is out of the band live
    assert Decimal(opened["box"]["price"]) == 20_500
    assert (await client.post("/api/v1/subquests/1/open", headers=ME)).status_code == 409  # once
    # stage 2's marks were from before it began
    assert (await client.post("/api/v1/subquests/2/open", headers=ME)).status_code == 409
    await done_tasks("me", 2)  # done again, now
    assert (await client.post("/api/v1/subquests/2/open", headers=ME)).json()["box"]["symbol"] == "035720"

    village = (await client.get("/api/v1/villages/me", headers=ME)).json()
    assert {(h["symbol"], Decimal(h["quantity"]), Decimal(h["price"])) for h in village["holdings"]} == {("000660", 1, 20_500), ("035720", 1, 41_000)}

    await done_tasks("me", 3)
    assert (await client.post("/api/v1/subquests/3/open", headers=ME)).json()["box"]["symbol"] == "005930"
    await done_tasks("me", 4)
    assert (await client.post("/api/v1/subquests/4/open", headers=ME)).status_code == 503  # no platinum stock


async def test_a_new_stage_counts_only_what_is_done_after_it_begins(client, market):
    valleys = subquests._chapter(0)
    db, sessions = await _db()
    add_cash(db, "me", Decimal(10_000_000), "seed_grant")
    db.add_all([QuestProgress(owner_id="me", quest_code=code) for code in valleys])
    await db.commit()
    await sessions.aclose()
    buy = {"symbol": "005930", "side": "buy", "quantity": 1}
    await attacked("me", 2)
    assert (await client.post("/api/v1/orders", json=buy, headers=ME)).status_code == 201
    await done_tasks("me", 1)  # stage 1's shop marks are already there from the purchase

    async def stage_2() -> set[str]:
        rows = (await client.get("/api/v1/subquests", headers=ME)).json()
        return {t["key"] for t in rows[1]["tasks"] if t["done"]}

    async def replay(code: str) -> None:
        played = await client.post(f"/api/v1/quests/{code}/play", json={"card_code": quest_defs()[code].answer}, headers=ME)
        assert played.json()["correct"] and Decimal(played.json()["reward"]) == 0  # already cleared: no second reward

    assert (await client.post("/api/v1/subquests/1/open", headers=ME)).status_code == 200
    # The valleys, the 2-star attack and the 시총 1위 purchase were before stage 2. Total assets count as they are.
    assert await stage_2() == {"village"}

    for code in valleys[:-1]:
        await replay(code)
    assert await stage_2() == {"village"}
    await replay(valleys[-1])
    await attacked("me", 2)
    assert (await client.post("/api/v1/orders", json=buy, headers=ME)).status_code == 201
    assert await stage_2() == {"adventure", "battle", "shop2", "village"}


async def test_hero_box_has_no_ceiling(client, market):
    db, sessions = await _db()
    stock, quote = await subquests.draw_stock(db, app.state.prices, 6)
    await sessions.aclose()
    assert (stock.symbol, quote.price) == ("373220", 900_000)


async def test_tier_boxes_first_per_tier_reached_and_one_a_month(client, market):
    db, sessions = await _db()
    add_cash(db, "me", Decimal(12_000_000), "seed_grant")  # silver (rank 1)
    await db.commit()
    await sessions.aclose()
    assert (await client.get("/api/v1/tier/boxes", headers=ME)).json() == []

    first = await client.post("/api/v1/tier/boxes/f1/open", headers=ME)
    assert first.status_code == 200
    assert (first.json()["box"], first.json()["rank"], first.json()["symbol"]) == ("f1", 1, "035720")  # silver band
    assert (await client.post("/api/v1/tier/boxes/f0/open", headers=ME)).json()["symbol"] == "000660"  # skipped tiers too
    assert (await client.post("/api/v1/tier/boxes/f1/open", headers=ME)).status_code == 409  # once
    assert (await client.post("/api/v1/tier/boxes/f2/open", headers=ME)).status_code == 409  # gold not reached
    assert (await client.post("/api/v1/tier/boxes/f9/open", headers=ME)).status_code == 404

    month = (await client.post("/api/v1/tier/boxes/m/open", headers=ME)).json()
    assert month["box"].startswith("m20") and month["rank"] == 1
    assert (await client.post("/api/v1/tier/boxes/m/open", headers=ME)).status_code == 409  # once a month

    village = (await client.get("/api/v1/villages/me", headers=ME)).json()
    assert {h["symbol"]: Decimal(h["quantity"]) for h in village["holdings"]} == {"035720": 2, "000660": 1}
    assert len((await client.get("/api/v1/tier/boxes", headers=ME)).json()) == 3
