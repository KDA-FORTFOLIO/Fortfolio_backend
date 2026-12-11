import math
from datetime import timedelta
from decimal import Decimal

import pytest

from app.api.routes import game
from app.core.config import settings
from app.db.models import CardHand, Portfolio, PortfolioHolding
from app.db.session import get_db
from app.main import app
from app.stress.bundle import get_bundle

pytestmark = pytest.mark.anyio

ATTACKER = {"X-Debug-User-ID": "attacker"}
DEFENDER = {"X-Debug-User-ID": "defender"}

HOLDINGS = [("005930", "삼성전자", 10, 70000), ("003490", "대한항공", 20, 25000), ("999999", "미분석종목", 1, 10000)]


async def seed_village(owner_id: str, holdings=HOLDINGS) -> None:
    """Write a village straight to the DB; in the game only orders change one."""
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    db.add(Portfolio(owner_id=owner_id, holdings=[
        PortfolioHolding(symbol=s, name=n, quantity=Decimal(q), price=Decimal(p), market_value=Decimal(q * p))
        for s, n, q, p in holdings
    ]))
    await db.commit()
    await sessions.aclose()


async def give_hand(owner_id: str, *codes: str) -> None:
    """Set a player's hand straight in the DB; in the game GET /hand/me deals it at random."""
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    await db.merge(CardHand(owner_id=owner_id, card_codes=list(codes)))
    await db.commit()
    await sessions.aclose()


async def test_cards_come_from_bundle(client):
    response = await client.get("/api/v1/cards")
    assert response.status_code == 200
    cards = response.json()
    assert len(cards) == len(get_bundle().cards)
    tightening = cards[0]
    assert all(c["baseline"] is not None and c["tier"] is None for c in cards)
    shock = get_bundle().card("tightening_shock").shock
    nasdaq = next(f for f in tightening["factors"] if f["code"] == "nasdaq")
    assert nasdaq["display_change"] == pytest.approx(math.expm1(shock["nasdaq"]), abs=1e-6)
    rate = next(f for f in tightening["factors"] if f["code"] == "rate")
    assert rate["display_change"] == pytest.approx(shock["rate"])
    impacts = [row["average_impact_pct"] for row in tightening["sector_impacts"]]
    assert len(impacts) == 9 and impacts == sorted(impacts)
    members = [m for m in get_bundle().stocks.values() if m.cell.startswith("10") and not m.etf]
    energy_chem = next(row for row in tightening["sector_impacts"] if row["code"] == "10")
    assert energy_chem["name"] == "에너지화학" and energy_chem["stock_count"] == len(members)
    expected = sum(math.expm1(m.beta * get_bundle().card("tightening_shock").sector_moves[m.cell]) for m in members)
    assert energy_chem["average_impact_pct"] == pytest.approx(expected / len(members), abs=1e-6)
    assert (await client.get("/api/v1/cards/nope")).status_code == 404


THREE = ["yen_carry_unwind", "brexit_vote", "financial_crisis"]


def attack_body(defender_id="defender", cards=THREE):
    return {"defender_id": defender_id, "card_codes": list(cards)}


async def test_attack_flow(client):
    await seed_village("defender")
    await give_hand("attacker", *THREE, "us_downgrade")

    response = await client.post("/api/v1/attacks", json=attack_body(), headers=ATTACKER)
    assert response.status_code == 201, response.text
    attack = response.json()
    assert attack["holdings"] == []
    results = attack["card_results"]
    assert [r["card_code"] for r in results] == THREE and [r["play_order"] for r in results] == [1, 2, 3]
    assert all(r["analysis_version"] == get_bundle().analysis_version for r in results)
    for result in results:
        market = math.expm1(get_bundle().card(result["card_code"]).market_moves["ALL"])
        assert float(result["market_return_pct"]) == pytest.approx(market, abs=1e-8)
        assert result["star"] == (Decimal(result["weighted_return_pct"]) < Decimal(result["market_return_pct"]))
    assert attack["stars"] == sum(r["star"] for r in results)
    total = sum(Decimal(r["weighted_return_pct"]) for r in results)
    assert Decimal(attack["weighted_return_pct"]) == total  # cards add up
    assert Decimal(attack["destruction_pct"]) == min(Decimal(1), max(Decimal(0), -total))
    sources = {d["symbol"]: d["model_source"] for d in results[0]["impact_details"]}
    assert sources == {"005930": "symbol", "003490": "symbol", "999999": "market"}
    assert all(d["impact_pct"] > -1 for d in results[0]["impact_details"])

    as_defender = await client.get(f"/api/v1/attacks/{attack['id']}", headers=DEFENDER)
    assert as_defender.status_code == 200
    assert len(as_defender.json()["holdings"]) == 3
    stranger = await client.get(f"/api/v1/attacks/{attack['id']}", headers={"X-Debug-User-ID": "x"})
    assert stranger.status_code == 403


async def test_attack_rejections(client):
    await seed_village("defender")
    await give_hand("attacker", *THREE)
    own = await client.post("/api/v1/attacks", json=attack_body(), headers=DEFENDER)
    assert own.status_code == 422
    for cards in (THREE[:2], [*THREE, "us_downgrade"], ["yen_carry_unwind", "yen_carry_unwind", "brexit_vote"]):
        assert (await client.post("/api/v1/attacks", json=attack_body(cards=cards), headers=ATTACKER)).status_code == 422
    unknown = await client.post("/api/v1/attacks", json=attack_body(cards=["nope", *THREE[1:]]), headers=ATTACKER)
    assert unknown.status_code == 404
    nobody = await client.post("/api/v1/attacks", json=attack_body("ghost"), headers=ATTACKER)
    assert nobody.status_code == 404
    not_dealt = await client.post("/api/v1/attacks", json=attack_body(cards=["us_downgrade", *THREE[1:]]), headers=ATTACKER)
    assert not_dealt.status_code == 409


async def test_hand_is_dealt_once_and_used_by_one_attack(client):
    await seed_village("defender")
    first = [c["code"] for c in (await client.get("/api/v1/hand/me", headers=ATTACKER)).json()]
    assert len(first) == len(set(first)) == 8
    assert all(get_bundle().card(code) for code in first)
    assert [c["code"] for c in (await client.get("/api/v1/hand/me", headers=ATTACKER)).json()] == first

    played = await client.post("/api/v1/attacks", json=attack_body(cards=first[:3]), headers=ATTACKER)
    assert played.status_code == 201, played.text
    again = await client.post("/api/v1/attacks", json=attack_body(cards=first[3:6]), headers=ATTACKER)
    assert again.status_code == 409  # the hand was used up; ask for a new one
    assert len((await client.get("/api/v1/hand/me", headers=ATTACKER)).json()) == 8

    await give_hand("attacker", "yen_carry_unwind", "card_removed_from_bundle")
    redealt = [c["code"] for c in (await client.get("/api/v1/hand/me", headers=ATTACKER)).json()]
    assert len(redealt) == 8 and "card_removed_from_bundle" not in redealt


@pytest.mark.parametrize("env", ["local", "development"])
async def test_debug_identity_allowed_on_dev_servers(client, monkeypatch, env):
    monkeypatch.setattr(settings, "app_env", env)
    await seed_village("defender")
    assert (await client.get("/api/v1/portfolio/me", headers=DEFENDER)).status_code == 200


async def test_debug_identity_rejected_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    assert (await client.get("/api/v1/portfolio/me", headers=DEFENDER)).status_code == 401
    assert (await client.get("/api/v1/portfolio/me")).status_code == 401


async def test_portfolio_has_sector_and_live_price(client):
    from app.db.models import KricsSector, Stock
    from app.integrations.kiwoom.client import KiwoomClient
    from app.prices import PriceService
    from tests.test_prices import SAMSUNG, kiwoom_transport

    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    db.add_all([
        KricsSector(code="50", level=1, name="IT", slug="it", parent_code=None),
        KricsSector(code="5030", level=2, name="반도체 및 디스플레이", slug="semiconductors_display", parent_code="50"),
        Stock(symbol="005930", name="삼성전자", market="KOSPI", sector_code="50", group_code="5030", source="krx"),
    ])
    await db.commit()
    await sessions.aclose()

    # Without Kiwoom keys: sectors still come back, and the village is valued at the saved prices.
    await seed_village("defender")
    body = (await client.get("/api/v1/portfolio/me", headers=DEFENDER)).json()
    samsung, unknown = body["holdings"][0], body["holdings"][2]
    assert (samsung["sector_code"], samsung["sector_slug"], samsung["group_name"]) == ("50", "it", "반도체 및 디스플레이")
    assert samsung["current_price"] is None and unknown["sector_code"] is None
    assert Decimal(body["current_total_value"]) == Decimal(body["total_value"])

    kiwoom = KiwoomClient("mock", "k", "s", transport=kiwoom_transport([], info={"005930": SAMSUNG}), min_interval=0)
    app.state.prices = PriceService(kiwoom)
    try:
        body = (await client.get("/api/v1/portfolio/me", headers=DEFENDER)).json()
    finally:
        await app.state.prices.aclose()
        app.state.prices = None
    samsung = body["holdings"][0]
    assert Decimal(samsung["current_price"]) == Decimal("71900") and Decimal(samsung["current_value"]) == Decimal("719000")
    # Samsung at 71,900 x 10, the other two at their saved values (no live price).
    assert Decimal(body["current_total_value"]) == Decimal("719000") + Decimal("500000") + Decimal("10000")


async def test_stress_test_scores_any_holdings_without_saving(client):
    body = {"card_code": "financial_crisis", "holdings": [
        {"symbol": "005930", "name": "삼성전자", "weight": 3},
        {"symbol": "G5030", "name": "반도체 평균", "weight": 1, "asset_group": "5030"},
    ]}
    response = await client.post("/api/v1/stress-test", json=body, headers=ATTACKER)
    assert response.status_code == 200
    result = response.json()
    rows = {row["symbol"]: row for row in result["impact_details"]}
    assert result["card_name"] == "금융위기" and rows["005930"]["weight"] == pytest.approx(0.75)
    assert rows["005930"]["model_source"] == "symbol" and rows["G5030"]["model_source"] == "sector"
    expected = sum(row["weight"] * row["impact_pct"] for row in rows.values())
    assert float(result["weighted_return_pct"]) == pytest.approx(expected, abs=1e-6)
    # the same market line and star rule as an attack, so a preview card agrees with the attack's result
    market = float(result["market_return_pct"])
    assert market < 0 and result["star"] == (float(result["weighted_return_pct"]) < market)

    # a sector ETF bought in the shop has no asset_group: it must still follow its own sector, not the market
    etf = {"card_code": "financial_crisis", "holdings": [{"symbol": "091160", "name": "KODEX 반도체", "weight": 1}]}
    row = (await client.post("/api/v1/stress-test", json=etf, headers=ATTACKER)).json()["impact_details"][0]
    assert row["model_source"] == "symbol" and row["sector"] == "반도체 및 디스플레이" and "ETF" in row["reason"]
    # a whole-market ETF follows its market's average, and its reason says so
    etf["holdings"] = [{"symbol": "069500", "name": "KODEX 200", "weight": 1}]
    row = (await client.post("/api/v1/stress-test", json=etf, headers=ATTACKER)).json()["impact_details"][0]
    assert row["model_source"] == "symbol" and "코스피 종목 평균" in row["reason"] and "시장 전체를 묶은 ETF" in row["reason"]
    assert row["factor_contributions"]["sector"] == 0

    assert (await client.get("/api/v1/attacks/received", headers=ATTACKER)).json() == []
    assert (await client.post("/api/v1/stress-test", json={**body, "card_code": "nope"}, headers=ATTACKER)).status_code == 404
    assert (await client.post("/api/v1/stress-test", json={**body, "holdings": []}, headers=ATTACKER)).status_code == 422
    assert (await client.post("/api/v1/stress-test", json=body)).status_code == 401

async def test_raid_reservation_hides_target_and_blocks_other_attackers(client):
    await seed_village("defender")
    await give_hand("attacker", *THREE)
    await give_hand("challenger", *THREE)
    challenger = {"X-Debug-User-ID": "challenger"}
    target = "/api/v1/villages/defender/raid-reservation"

    reserved = await client.post(target, headers=ATTACKER)
    assert reserved.status_code == 201, reserved.text
    token = reserved.json()["reservation_id"]
    assert not (await client.get("/api/v1/villages", headers=challenger)).json()
    assert (await client.post(target, headers=challenger)).status_code == 409
    assert (await client.post("/api/v1/attacks", json=attack_body(), headers=challenger)).status_code == 409
    assert (await client.delete(f"{target}/{token}", headers=challenger)).status_code == 204
    assert (await client.post(target, headers=challenger)).status_code == 409
    assert (await client.delete(f"{target}/{token}", headers=ATTACKER)).status_code == 204
    assert (await client.get("/api/v1/villages", headers=challenger)).json()[0]["owner_id"] == "defender"

    next_token = (await client.post(target, headers=ATTACKER)).json()["reservation_id"]
    stale = await client.post("/api/v1/attacks", json={**attack_body(), "reservation_id": token}, headers=ATTACKER)
    assert stale.status_code == 409
    attack = await client.post("/api/v1/attacks", json={**attack_body(), "reservation_id": next_token}, headers=ATTACKER)
    assert attack.status_code == 201, attack.text
    assert (await client.get("/api/v1/villages", headers=challenger)).json()[0]["owner_id"] == "defender"


async def test_raid_reservation_expires_and_rotates(client, monkeypatch):
    await seed_village("defender")
    await seed_village("other")
    await give_hand("attacker", *THREE)
    await give_hand("challenger", *THREE)
    challenger = {"X-Debug-User-ID": "challenger"}
    target = "/api/v1/villages/defender/raid-reservation"

    async def listed(headers, q=None):
        response = await client.get("/api/v1/villages", params={"q": q} if q else None, headers=headers)
        return {row["owner_id"] for row in response.json()}

    async def attack(headers, token=None):
        body = attack_body() if token is None else {**attack_body(), "reservation_id": token}
        return await client.post("/api/v1/attacks", json=body, headers=headers)

    assert (await client.post(target)).status_code == 401
    assert (await client.post("/api/v1/villages/attacker/raid-reservation", headers=ATTACKER)).status_code == 422
    assert (await client.post("/api/v1/villages/nobody/raid-reservation", headers=ATTACKER)).status_code == 404

    first = (await client.post(target, headers=ATTACKER)).json()["reservation_id"]
    assert "defender" not in await listed(challenger, q="def")
    assert "defender" in await listed(ATTACKER, q="def")  # not busy to the one holding it
    assert (await attack(challenger)).json()["detail"] == "Target village is busy"
    # Reserving again replaces the token, so a late release of the old one changes nothing.
    second = (await client.post(target, headers=ATTACKER)).json()["reservation_id"]
    assert (await client.delete(f"{target}/{first}", headers=ATTACKER)).status_code == 204
    assert (await attack(ATTACKER, first)).json()["detail"] == "Raid reservation expired"
    assert (await client.post(target, headers=challenger)).status_code == 409

    # One reservation per attacker: moving to another village frees the first.
    await client.post("/api/v1/villages/other/raid-reservation", headers=ATTACKER)
    assert await listed(challenger) == {"defender"}  # "other" is held now
    assert (await attack(ATTACKER, second)).json()["detail"] == "Raid reservation expired"

    # An expired lease blocks nobody; its owner is told so when they send the token.
    monkeypatch.setattr(game, "RAID_RESERVATION_TTL", timedelta(seconds=-1))
    expired = (await client.post(target, headers=ATTACKER)).json()["reservation_id"]
    assert "defender" in await listed(challenger)
    assert (await attack(ATTACKER, expired)).json()["detail"] == "Raid reservation expired"
    monkeypatch.setattr(game, "RAID_RESERVATION_TTL", timedelta(minutes=5))
    taken = await client.post(target, headers=challenger)
    assert taken.status_code == 201, taken.text
    assert (await attack(ATTACKER, expired)).json()["detail"] == "Target village is busy"
    done = await attack(challenger, taken.json()["reservation_id"])
    assert done.status_code == 201, done.text
    assert (await client.post(target, headers=ATTACKER)).status_code == 201


async def test_failed_attack_keeps_the_raid_reservation(client):
    await seed_village("defender")
    await give_hand("attacker", *THREE)
    await seed_village("attacker")  # assets but no cash, so the attack fee cannot be paid
    target = "/api/v1/villages/defender/raid-reservation"
    token = (await client.post(target, headers=ATTACKER)).json()["reservation_id"]

    body = {**attack_body(), "reservation_id": token}
    failed = await client.post("/api/v1/attacks", json=body, headers=ATTACKER)
    assert (failed.status_code, failed.json()["detail"]) == (409, "Not enough game cash")
    assert (await client.post(target, headers={"X-Debug-User-ID": "challenger"})).status_code == 409


async def test_a_live_raid_reservation_needs_its_token_even_from_its_owner(client, monkeypatch):
    await seed_village("defender")
    await give_hand("attacker", *THREE)
    target = "/api/v1/villages/defender/raid-reservation"
    assert (await client.post(target, headers=ATTACKER)).status_code == 201

    # Another tab or an old app of the same player must not spend the lease without its token.
    refused = await client.post("/api/v1/attacks", json=attack_body(), headers=ATTACKER)
    assert (refused.status_code, refused.json()["detail"]) == (409, "Target village is busy")
    assert (await client.post(target, headers={"X-Debug-User-ID": "challenger"})).status_code == 409

    # Once it has expired the village is free again, so a tokenless attack goes through (hand untouched above).
    monkeypatch.setattr(game, "RAID_RESERVATION_TTL", timedelta(seconds=-1))
    assert (await client.post(target, headers=ATTACKER)).status_code == 201
    done = await client.post("/api/v1/attacks", json=attack_body(), headers=ATTACKER)
    assert done.status_code == 201, done.text
