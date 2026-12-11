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
from app.stress.bundle import get_bundle
from app.services.economy import add_cash
from tests.test_api import THREE, attack_body, give_hand, seed_village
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
    assert (await client.post("/api/v1/tutorial/attack", json={"card_code": "yen_carry_unwind"}, headers=headers)).status_code == 200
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

    body = (await client.post("/api/v1/tutorial/attack", json={"card_code": "yen_carry_unwind"}, headers=ME)).json()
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


def test_quiz_answer_hits_the_village_and_the_others_do_not():
    from app.api.routes.quests import quest_defs, sector_only_impact
    from app.krics.taxonomy import GROUPS

    sector_of_group = {group.name: group.parent_code for group in GROUPS}
    bundle = get_bundle()
    quizzes = [q for q in quest_defs().values() if q.answer]
    assert [q.code for q in quizzes] == [f"stage_{n}" for n in range(1, 9)]
    for quest in quizzes:
        cards = {code: bundle.card(code) for code in quest.cards}
        assert all(card is not None and card.kind == "sector" for card in cards.values()), quest.code
        hit = {code: sector_of_group[card.sector_effects[0].sector] for code, card in cards.items()}
        assert hit[quest.answer] == quest.sector_code, quest.code
        assert all(sector != quest.sector_code for code, sector in hit.items() if code != quest.answer), quest.code
        impacts = {code: sector_only_impact(bundle, card, quest).weighted_return_pct for code, card in cards.items()}
        assert impacts[quest.answer] < 0, quest.code
        assert all(impact == 0 for code, impact in impacts.items() if code != quest.answer), quest.code


async def test_quiz_one_card_at_a_time_pays_the_first_success(client):
    quests = (await client.get("/api/v1/quests", headers=ME)).json()
    assert [sum(q["chapter"] == k for q in quests) for k in (0, 1, 2)] == [4, 4, 7]  # stages 1-4, 5-8, 9-15
    assert {q["chapter"]: Decimal(q["reward"]) for q in quests} == {0: 60_000, 1: 100_000, 2: 200_000}
    assert [q["mode"] for q in quests] == ["quiz"] * 8 + ["battle"] * 7
    assert not any(q["cleared"] for q in quests) and "answer" not in quests[0]
    stage_1 = quests[0]
    assert stage_1["cards"] == sorted(["memory_winter_2024", "ex_dividend_2021", "china_hallyu_ban_2016", "hlb_trial_2019"])

    async def play(code, card):
        return await client.post(f"/api/v1/quests/{code}/play", json={"card_code": card}, headers=ME)

    wrong = (await play("stage_1", "hlb_trial_2019")).json()
    assert (wrong["correct"], Decimal(wrong["reward"]), wrong["quest"]["cleared"]) == (False, 0, False)
    assert Decimal(wrong["impact"]["weighted_return_pct"]) == 0
    right = (await play("stage_1", "memory_winter_2024")).json()
    assert (right["correct"], Decimal(right["reward"]), right["quest"]["cleared"]) == (True, 60_000, True)
    assert Decimal(right["impact"]["weighted_return_pct"]) < 0 and right["card_name"]
    assert Decimal((await play("stage_1", "memory_winter_2024")).json()["reward"]) == 0  # replay pays nothing
    assert Decimal((await play("stage_5", "sillajen_trial_2019")).json()["reward"]) == 100_000
    assert await cash(client) == 160_000

    assert (await play("stage_1", "deepseek_2025")).status_code == 422  # not one of its four
    assert (await play("stage_9", "deepseek_2025")).status_code == 409  # a battle valley
    assert (await play("nope", "deepseek_2025")).status_code == 404


async def test_battle_valley_succeeds_on_one_card_and_pays_once(client, monkeypatch):
    async def attack(code, card_market_beats):
        """Play `code`; the first `card_market_beats` cards hurt the village more than their market."""
        played = iter([-1.0] * card_market_beats + [0.5] * (3 - card_market_beats))
        monkeypatch.setattr(game_routes, "play_card", lambda *_: {"noise_scale": 1.0, "weighted_return_pct": next(played), "equal_weight_return_pct": 0.0, "impact_details": []})
        await give_hand("me", *THREE)
        return await client.post(f"/api/v1/quests/{code}/attack", json={"card_codes": THREE}, headers=ME)

    failed = (await attack("stage_11", 0)).json()
    assert (failed["success"], Decimal(failed["reward"]), failed["quest"]["cleared"]) == (False, 0, False)
    won = (await attack("stage_11", 1)).json()
    assert (won["success"], Decimal(won["reward"]), won["quest"]["cleared"]) == (True, 200_000, True)
    assert Decimal((await attack("stage_11", 3)).json()["reward"]) == 0
    assert await cash(client) == 200_000

    assert (await client.post("/api/v1/quests/stage_11/attack", json={"card_codes": THREE}, headers=ME)).status_code == 409  # hand used up
    assert (await attack("stage_1", 1)).status_code == 409  # a quiz valley
    assert (await client.post("/api/v1/quests/nope/attack", json={"card_codes": THREE}, headers=ME)).status_code == 404
    same = ["yen_carry_unwind", "yen_carry_unwind", "brexit_vote"]
    assert (await client.post("/api/v1/quests/stage_11/attack", json={"card_codes": same}, headers=ME)).status_code == 422


async def test_every_valley_village_is_modeled(client):
    from app.api.routes.quests import quest_defs

    stocks = get_bundle().stocks
    for quest in quest_defs().values():
        assert sum(h.weight for h in quest.holdings) == pytest.approx(1)
        assert all(stocks[h.symbol] for h in quest.holdings), quest.code


async def give_cash(owner_id: str, amount: int) -> None:
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    add_cash(db, owner_id, Decimal(amount), "seed_grant")
    await db.commit()
    await sessions.aclose()


def every_card_returns(weighted: float):
    """A play_card stand-in: every card moves the village by `weighted`."""
    def play(bundle, card, positions, seed):
        return {"noise_scale": 1.0, "weighted_return_pct": weighted, "equal_weight_return_pct": weighted, "impact_details": []}
    return play


async def attack_rival(client):
    await give_hand("me", *THREE)
    response = await client.post("/api/v1/attacks", json=attack_body("rival"), headers=ME)
    assert response.status_code == 201, response.text
    return response.json()


async def test_pvp_find_view_attack_and_record(client):
    await seed_village("rival", [("003490", "대한항공", 10, 25000)])
    await client.post("/api/v1/tutorial/start", headers={"X-Debug-User-ID": "empty"})  # village with no buildings

    villages = (await client.get("/api/v1/villages", headers=ME)).json()
    assert villages == [{"owner_id": "rival", "buildings": 1}]
    assert (await client.get("/api/v1/villages/rival", headers=ME)).json()["holdings"][0]["name"] == "대한항공"
    assert (await client.get("/api/v1/villages/empty", headers=ME)).status_code == 404

    await give_cash("me", 1_000_000)
    made = await attack_rival(client)
    received = (await client.get("/api/v1/attacks/received", headers=RIVAL)).json()
    assert [(a["id"], a["card_codes"], a["stars"]) for a in received] == [(made["id"], THREE, made["stars"])]
    assert len(received[0]["card_names"]) == 3
    assert (await client.get("/api/v1/attacks/received", headers=ME)).json() == []


async def test_stars_pay_the_attacker_and_cost_the_defender(client, prices, monkeypatch):
    await seed_village("rival", [("005930", "삼성전자", 10, 70000)])  # live 71,900 x 10, no cash
    await give_cash("me", 1_000_000)  # total assets 1,000,000

    monkeypatch.setattr(game_routes, "play_card", every_card_returns(-1.0))  # every card beats its market: 3 stars
    made = await attack_rival(client)
    assert (made["stars"], Decimal(made["destruction_pct"])) == (3, 1)  # -300% shows as fully destroyed
    assert Decimal(made["fee"]) == 1_000  # 0.1% of 1,000,000
    assert (made["reward_stars"], Decimal(made["reward"])) == (3, 30_000)  # 1% a star
    assert await cash(client) == 1_000_000 - 1_000 + 30_000
    assert (made["loss_stars"], Decimal(made["loss"])) == (3, 7_190)  # 1/3% a star of 719,000

    # The rival had no cash: one share was sold (71,900 - fee 10 - tax 143) and 7,190 taken from it.
    assert await cash(client, RIVAL) == 71_900 - 10 - 143 - 7_190
    [broken] = made["broken_buildings"]
    assert (broken["attacker_id"], broken["symbol"], Decimal(broken["quantity"]), Decimal(broken["price"])) == ("me", "005930", 1, 71_900)
    assert Decimal((await client.get("/api/v1/portfolio/me", headers=RIVAL)).json()["holdings"][0]["quantity"]) == 9
    [sold] = (await client.get("/api/v1/orders/me", headers=RIVAL)).json()
    assert (sold["side"], Decimal(sold["quantity"])) == ("sell", 1)

    shown = (await client.get("/api/v1/broken-buildings/me", headers=RIVAL)).json()
    assert [b["id"] for b in shown] == [broken["id"]] and shown[0]["attack_id"] == made["id"]
    assert (await client.post(f"/api/v1/broken-buildings/{broken['id']}/dismiss", headers=ME)).status_code == 404
    assert (await client.post(f"/api/v1/broken-buildings/{broken['id']}/dismiss", headers=RIVAL)).status_code == 204
    assert (await client.get("/api/v1/broken-buildings/me", headers=RIVAL)).json() == []
    [summary] = (await client.get("/api/v1/attacks/received", headers=RIVAL)).json()
    assert (summary["stars"], Decimal(summary["loss"])) == (3, 7_190)

    # Rival now holds cash, so the next loss comes from it and nothing is sold.
    await attack_rival(client)
    assert len((await client.get("/api/v1/orders/me", headers=RIVAL)).json()) == 1


async def test_no_star_still_costs_the_fee(client, monkeypatch):
    await seed_village("rival")
    await give_cash("me", 1_000_000)
    monkeypatch.setattr(game_routes, "play_card", every_card_returns(0.5))  # the village went up
    made = await attack_rival(client)
    assert (made["stars"], Decimal(made["destruction_pct"]), Decimal(made["reward"]), Decimal(made["loss"])) == (0, 0, 0, 0)
    assert await cash(client) == 999_000


async def test_attack_needs_cash_for_the_fee(client):
    await seed_village("rival")
    await seed_village("me", [("003490", "대한항공", 10, 25000)])  # assets but no cash
    await give_hand("me", *THREE)
    response = await client.post("/api/v1/attacks", json=attack_body("rival"), headers=ME)
    assert response.status_code == 409
    assert (await client.get("/api/v1/attacks/received", headers=RIVAL)).json() == []
    assert [c["code"] for c in (await client.get("/api/v1/hand/me", headers=ME)).json()] == THREE  # hand kept


async def test_daily_caps(client, monkeypatch):
    await seed_village("rival")
    await give_cash("rival", 3_000_000)
    await give_cash("me", 1_000_000)
    monkeypatch.setattr(game_routes, "play_card", every_card_returns(-1.0))
    monkeypatch.setattr(game_routes, "DAILY_REWARD_STARS", 4)
    monkeypatch.setattr(game_routes, "DAILY_LOSS_STARS", 5)

    first = await attack_rival(client)
    assert (first["reward_stars"], first["loss_stars"]) == (3, 3)
    second = await attack_rival(client)  # 1 reward star and 2 loss stars left today
    assert (second["stars"], second["reward_stars"], second["loss_stars"]) == (3, 1, 2)
    before = await cash(client), await cash(client, RIVAL)
    free = await attack_rival(client)  # attacker at the cap: no fee, no reward, no loss
    assert (free["stars"], Decimal(free["fee"]), free["reward_stars"], free["loss_stars"]) == (3, 0, 0, 0)
    assert (await cash(client), await cash(client, RIVAL)) == before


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

    monkeypatch.setattr(game_routes, "TIERS", [("bronze", Decimal(0)), ("silver", Decimal(500000)), ("gold", Decimal(10**12))])
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (body["tier"], body["next_tier"], Decimal(body["next_tier_at"])) == ("silver", "gold", 10**12)
    assert [(step["tier"], step["floor"]) for step in body["ladder"]][-2:] == [("gold", "1000000000000"), ("master", None)]
    monkeypatch.setattr(game_routes, "TIERS", [("bronze", Decimal(0)), ("diamond", Decimal(1))])
    body = (await client.get("/api/v1/tier/me", headers=ME)).json()
    assert (body["tier"], body["next_tier"], body["next_tier_at"]) == ("diamond", "master", None)  # not a player, never ranked


async def test_tier_avatar_needs_a_recorded_achievement_and_stays_unlocked(client):
    from tests.test_friends import add_players

    await add_players("collector", *(f"rival{i}" for i in range(10)))
    headers = {"X-Debug-User-ID": "collector"}
    for i in range(10):
        await give_cash(f"rival{i}", 20_000_000)

    profile = "/api/v1/profile/me"
    tier = "/api/v1/tier/me"
    before = (await client.get(tier, headers=headers)).json()
    assert before["best_tier"] == "bronze"
    assert (await client.put(profile, headers=headers, json={"icon": "tier_silver"})).status_code == 403
    assert (await client.put(profile, headers=headers, json={"icon": "tier_invalid"})).status_code == 422

    await give_cash("collector", 30_000_000)
    after = (await client.get(tier, headers=headers)).json()
    assert (after["tier"], after["best_tier"]) == ("gold", "gold")
    for icon in ("tier_silver", "tier_gold"):
        assert (await client.put(profile, headers=headers, json={"icon": icon})).json()["icon"] == icon
    assert (await client.put(profile, headers=headers, json={"icon": "tier_platinum"})).status_code == 403

    await give_cash("collector", 970_000_000)  # 1B: the diamond floor, and the richest
    promoted = (await client.get(tier, headers=headers)).json()
    assert (promoted["tier"], promoted["best_tier"]) == ("master", "master")
    await give_cash("collector", -999_000_000)
    demoted = (await client.get(tier, headers=headers)).json()
    assert (demoted["tier"], demoted["best_tier"]) == ("bronze", "master")
    assert (await client.put(profile, headers=headers, json={"icon": "tier_master"})).json()["icon"] == "tier_master"
    assert (await client.get("/api/v1/auth/me", headers=headers)).json()["icon"] == "tier_master"


async def test_top_10_players_at_the_diamond_floor_are_heroes(client, monkeypatch):
    from tests.test_friends import add_players

    monkeypatch.setattr(game_routes, "HERO_FLOOR", Decimal(8_000))

    names = [f"p{i:02d}" for i in range(12)]
    await add_players(*names)
    for i, name in enumerate(names):
        await give_cash(name, 1_000 * (i + 1))  # p11 richest
    await seed_village("p00", [("999999", "미분석종목", 1, 50_000)])  # no live price: counted at cost, now first
    await give_cash("not_a_player", 10**9)  # a debug id with no players row is not ranked

    top = (await client.get("/api/v1/tier/top", headers=ME)).json()
    assert top[:3] == [{"rank": 1, "nickname": "p00"}, {"rank": 2, "nickname": "p11"}, {"rank": 3, "nickname": "p10"}]
    # p06 (7,000) and below are in the top 10 but under the floor: only six heroes.
    assert [row["nickname"] for row in top] == ["p00", *[f"p{i:02d}" for i in range(11, 6, -1)]]
    assert (await client.get("/api/v1/tier/me", headers={"X-Debug-User-ID": "p07"})).json()["tier"] == "master"
    under_floor = (await client.get("/api/v1/tier/me", headers={"X-Debug-User-ID": "p06"})).json()
    assert (under_floor["tier"], under_floor["next_tier"], under_floor["next_tier_at"]) == ("bronze", "silver", "10000000")
