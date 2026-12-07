from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.routes import game as game_routes
from app.db.models import KricsSector, Portfolio, Stock
from app.db.session import get_db
from app.integrations.kiwoom.client import KiwoomClient
from app.main import app
from app.prices import PriceService
from tests.test_api import give_hand, seed_village
from tests.test_prices import SAMSUNG, kiwoom_transport

pytestmark = pytest.mark.anyio

ME = {"X-Debug-User-ID": "me"}
RIVAL = {"X-Debug-User-ID": "rival"}


async def add_samsung():
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    db.add_all([
        KricsSector(code="50", level=1, name="IT", slug="it", parent_code=None),
        KricsSector(code="5030", level=2, name="반도체", slug="semis", parent_code="50"),
        Stock(symbol="005930", name="삼성전자", market="KOSPI", sector_code="50", group_code="5030", source="krx"),
    ])
    await db.commit()
    await sessions.aclose()


@pytest.fixture
async def prices():
    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport([], info={"005930": SAMSUNG}), min_interval=0)
    app.state.prices = PriceService(kiwoom)
    yield
    await app.state.prices.aclose()
    app.state.prices = None


async def cash(client, headers=ME) -> Decimal:
    return Decimal((await client.get("/api/v1/cash/me", headers=headers)).json()["balance"])


async def finish_tutorial(client, headers=ME):
    for path in ("start", "buy"):
        assert (await client.post(f"/api/v1/tutorial/{path}", headers=headers)).status_code == 200
    assert (await client.post("/api/v1/tutorial/attack", json={"card_code": "pandemic"}, headers=headers)).status_code == 200
    assert (await client.post("/api/v1/tutorial/sell", headers=headers)).status_code == 200


async def test_tutorial_ends_with_1_200_000(client):
    assert (await client.get("/api/v1/tutorial", headers=ME)).json()["step"] == "start"
    assert (await client.post("/api/v1/tutorial/buy", headers=ME)).status_code == 409  # steps in order

    assert (await client.post("/api/v1/tutorial/start", headers=ME)).json()["cash_balance"] == "1000000.00000000"
    assert (await client.post("/api/v1/tutorial/start", headers=ME)).status_code == 409  # only once

    body = (await client.post("/api/v1/tutorial/buy", headers=ME)).json()
    assert body["step"] == "attack" and Decimal(body["cash_balance"]) == 0
    [building] = (await client.get("/api/v1/portfolio/me", headers=ME)).json()["holdings"]
    assert building["name"] == "굳건주식" and Decimal(building["current_price"]) == Decimal("1000000")

    body = (await client.post("/api/v1/tutorial/attack", json={"card_code": "pandemic"}, headers=ME)).json()
    assert body["won"] is True and Decimal(body["reward"]) == Decimal("100000")
    assert body["result"]["impact_details"] and body["step"] == "sell"
    village = (await client.get("/api/v1/portfolio/me", headers=ME)).json()
    assert Decimal(village["current_total_value"]) == Decimal("1100000")  # +10%, cash not included

    body = (await client.post("/api/v1/tutorial/sell", headers=ME)).json()
    assert body["step"] == "done" and Decimal(body["cash_balance"]) == Decimal("1200000")
    assert (await client.get("/api/v1/portfolio/me", headers=ME)).json()["holdings"] == []
    reasons = [e["reason"] for e in (await client.get("/api/v1/cash/me", headers=ME)).json()["entries"]]
    assert sorted(reasons) == ["tutorial_buy", "tutorial_grant", "tutorial_reward", "tutorial_sell"]


async def test_buy_and_sell_at_live_price(client, prices):
    await add_samsung()
    await finish_tutorial(client)

    response = await client.post("/api/v1/orders", json={"symbol": "005930", "side": "buy", "quantity": 10}, headers=ME)
    assert response.status_code == 201, response.text
    bought = response.json()
    assert (Decimal(bought["order"]["fee"]), Decimal(bought["order"]["tax"])) == (107, 0)  # 719,000 x 0.015%
    assert Decimal(bought["cash_balance"]) == Decimal("1200000") - 719000 - 107
    too_many = await client.post("/api/v1/orders", json={"symbol": "005930", "side": "buy", "quantity": 100}, headers=ME)
    assert too_many.status_code == 409
    assert await cash(client) == Decimal("480893")  # the failed buy left nothing behind

    [samsung] = (await client.get("/api/v1/portfolio/me", headers=ME)).json()["holdings"]
    assert Decimal(samsung["quantity"]) == 10 and Decimal(samsung["price"]) == Decimal("71900")

    sold = (await client.post("/api/v1/orders", json={"symbol": "005930", "side": "sell", "quantity": 4}, headers=ME)).json()
    # 287,600: fee 43 (0.015%), tax 575 (0.20%); at the buy price the sell loses its costs.
    assert (Decimal(sold["order"]["fee"]), Decimal(sold["order"]["tax"])) == (43, 575)
    assert Decimal(sold["order"]["realized_pnl"]) == -618
    assert Decimal(sold["cash_balance"]) == Decimal("480893") + 287600 - 43 - 575
    oversell = await client.post("/api/v1/orders", json={"symbol": "005930", "side": "sell", "quantity": 7}, headers=ME)
    assert oversell.status_code == 409
    assert [o["side"] for o in (await client.get("/api/v1/orders/me", headers=ME)).json()] == ["sell", "buy"]

    assert (await client.post("/api/v1/orders", json={"symbol": "000000", "side": "buy", "quantity": 1}, headers=ME)).status_code == 404


async def test_orders_need_prices(client):
    await add_samsung()
    response = await client.post("/api/v1/orders", json={"symbol": "005930", "side": "buy", "quantity": 1}, headers=ME)
    assert response.status_code == 503


def test_average_price_and_realized_profit():
    from app.db.models import Portfolio
    from app.services.economy import add_shares, remove_shares

    village = Portfolio(owner_id="x", holdings=[])
    add_shares(village, "A", "A", Decimal(2), Decimal(100))
    add_shares(village, "A", "A", Decimal(2), Decimal(200))
    assert village.holdings[0].price == Decimal(150)
    assert remove_shares(village, "A", Decimal(1), Decimal(180)) == Decimal(30)
    assert village.holdings[0].market_value == Decimal(450)
    remove_shares(village, "A", Decimal(3), Decimal(100))
    assert village.holdings == []


async def test_quests_pay_once(client):
    quests = (await client.get("/api/v1/quests", headers=ME)).json()
    assert len(quests) == 9 and not any(q["completed"] for q in quests)
    code = quests[0]["code"]
    done = await client.post(f"/api/v1/quests/{code}/complete", headers=ME)
    assert done.status_code == 201 and done.json()["quest"]["completed"] is True
    assert Decimal(quests[0]["reward"]) == quests[0]["chapter"] * 100000
    assert await cash(client) == Decimal(quests[0]["reward"])
    assert (await client.post(f"/api/v1/quests/{code}/complete", headers=ME)).status_code == 409
    assert await cash(client) == Decimal(quests[0]["reward"])
    assert (await client.post("/api/v1/quests/nope/complete", headers=ME)).status_code == 404


async def test_pvp_find_view_attack_and_record(client, monkeypatch):
    await seed_village("rival", [("003490", "대한항공", 10, 25000)])
    await client.post("/api/v1/tutorial/start", headers={"X-Debug-User-ID": "empty"})  # village with no buildings

    villages = (await client.get("/api/v1/villages", headers=ME)).json()
    assert villages == [{"owner_id": "rival", "buildings": 1}]
    assert (await client.get("/api/v1/villages/rival", headers=ME)).json()["holdings"][0]["name"] == "대한항공"
    assert (await client.get("/api/v1/villages/empty", headers=ME)).status_code == 404

    monkeypatch.setattr(game_routes, "PVP_WIN_DAMAGE", Decimal("1"))  # every attack wins
    await give_hand("me", "pandemic")
    won = (await client.post("/api/v1/attacks", json={"defender_id": "rival", "card_code": "pandemic"}, headers=ME)).json()
    assert won["won"] is True and Decimal(won["reward"]) == game_routes.PVP_REWARD
    assert await cash(client) == game_routes.PVP_REWARD

    await give_hand("me", "pandemic")
    again = (await client.post("/api/v1/attacks", json={"defender_id": "rival", "card_code": "pandemic"}, headers=ME)).json()
    assert again["won"] is True and Decimal(again["reward"]) == 0  # same village: no second reward
    assert await cash(client) == game_routes.PVP_REWARD

    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    village = await db.scalar(select(Portfolio).where(Portfolio.owner_id == "rival").options(selectinload(Portfolio.holdings)))
    village.holdings[0].quantity += 1  # the rival bought one more share
    await db.commit()
    await sessions.aclose()
    await give_hand("me", "pandemic")
    changed = (await client.post("/api/v1/attacks", json={"defender_id": "rival", "card_code": "pandemic"}, headers=ME)).json()
    assert Decimal(changed["reward"]) == game_routes.PVP_REWARD
    assert await cash(client) == 2 * game_routes.PVP_REWARD

    monkeypatch.setattr(game_routes, "PVP_WIN_DAMAGE", Decimal("-1"))  # no attack can win
    await give_hand("me", "brexit_vote")
    lost = (await client.post("/api/v1/attacks", json={"defender_id": "rival", "card_code": "brexit_vote"}, headers=ME)).json()
    assert lost["won"] is False and Decimal(lost["reward"]) == 0
    assert await cash(client) == 2 * game_routes.PVP_REWARD

    received = (await client.get("/api/v1/attacks/received", headers=RIVAL)).json()
    assert [(a["card_code"], a["won"]) for a in received] == [("brexit_vote", False), ("pandemic", True), ("pandemic", True), ("pandemic", True)]
    assert (await client.get("/api/v1/attacks/received", headers=ME)).json() == []


async def test_village_search_by_nickname(client):
    for name in ["개미왕", "개미", "왕개미왕", "50%_bot", "고래"]:
        await seed_village(name, [("003490", "대한항공", 1, 25000)])
    await seed_village("me", [("003490", "대한항공", 1, 25000)])

    found = (await client.get("/api/v1/villages", params={"q": "개미"}, headers=ME)).json()
    assert [v["owner_id"] for v in found] == ["개미", "개미왕", "왕개미왕"]  # exact and shorter first
    assert [v["owner_id"] for v in (await client.get("/api/v1/villages", params={"q": "%_"}, headers=ME)).json()] == ["50%_bot"]
    assert (await client.get("/api/v1/villages", params={"q": "me"}, headers=ME)).json() == []  # never myself
    assert len((await client.get("/api/v1/villages", headers=ME)).json()) == 5
    assert (await client.get("/api/v1/villages", params={"q": ""}, headers=ME)).status_code == 422


async def test_tier_counts_cash_and_village(client, monkeypatch):
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (body["tier"], Decimal(body["total_assets"]), body["next_tier"]) == ("bronze", 0, "silver")

    await client.post("/api/v1/tutorial/start", headers=ME)
    await client.post("/api/v1/tutorial/buy", headers=ME)  # all cash now sits in one building
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (Decimal(body["cash"]), Decimal(body["village_value"]), Decimal(body["total_assets"])) == (0, 1000000, 1000000)

    monkeypatch.setattr(game_routes, "TIERS", [("bronze", Decimal(0)), ("silver", Decimal(500000)), ("master", Decimal(10**12))])
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (body["tier"], body["next_tier"], Decimal(body["next_tier_at"])) == ("silver", "master", 10**12)
    monkeypatch.setattr(game_routes, "TIERS", [("bronze", Decimal(0)), ("master", Decimal(1))])
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (body["tier"], body["next_tier"], body["next_tier_at"]) == ("master", None, None)
