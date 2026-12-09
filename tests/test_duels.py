from decimal import Decimal
from uuid import UUID

import pytest

from app.db.models import Duel
from app.db.session import get_db
from app.main import app
from app.services.economy import add_cash
from tests.test_api import THREE, seed_village
from tests.test_friends import add_players, as_
from tests.test_push import SUBSCRIPTION, sent  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio

URL = "/api/v1/duels"


async def set_cards(duel_id, challenger, opponent):
    """Deal fixed duel cards straight in the DB; in the game they are dealt at random."""
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    duel = await db.get(Duel, UUID(duel_id))
    duel.challenger_cards, duel.opponent_cards = list(challenger), list(opponent)
    await db.commit()
    await sessions.aclose()


async def give_cash(*names, amount=1_000_000):
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    for name in names:
        add_cash(db, name, Decimal(amount), "test")
    await db.commit()
    await sessions.aclose()


async def cash(client, name):
    return Decimal((await client.get("/api/v1/cash/me", headers=as_(name))).json()["balance"])


async def start(client, challenger="ant", opponent="whale"):
    await give_cash(challenger, opponent)
    duel = (await client.post(URL, json={"nickname": opponent}, headers=as_(challenger))).json()
    accepted = await client.post(f"{URL}/{duel['id']}/accept", headers=as_(opponent))
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


async def test_request_shows_up_and_can_be_refused_or_cancelled(client):
    await add_players("ant", "whale", "shark")
    for name in ("ant", "whale"):
        await seed_village(name)
    asked = await client.post(URL, json={"nickname": "whale"}, headers=as_("ant"))
    assert asked.status_code == 201
    duel = asked.json()
    assert (duel["status"], duel["challenger"], duel["opponent"], duel["turn"], duel["my_cards"]) == (
        "pending", "ant", "whale", None, []
    )
    [incoming] = (await client.get(URL, headers=as_("whale"))).json()
    assert (incoming["id"], incoming["challenger"], incoming["status"]) == (duel["id"], "ant", "pending")
    assert (await client.get(URL, headers=as_("shark"))).json() == []
    assert (await client.get(f"{URL}/{duel['id']}", headers=as_("shark"))).status_code == 404
    # One open duel per pair, whoever asks.
    assert (await client.post(URL, json={"nickname": "ant"}, headers=as_("whale"))).status_code == 409
    assert (await client.post(f"{URL}/{duel['id']}/accept", headers=as_("ant"))).status_code == 404  # my own request

    assert (await client.delete(f"{URL}/{duel['id']}", headers=as_("whale"))).status_code == 204  # refused
    assert (await client.get(URL, headers=as_("ant"))).json() == []
    again = (await client.post(URL, json={"nickname": "whale"}, headers=as_("ant"))).json()
    assert (await client.delete(f"{URL}/{again['id']}", headers=as_("ant"))).status_code == 204  # cancelled
    assert (await client.get(URL, headers=as_("whale"))).json() == []


async def test_request_rejections(client):
    await add_players("ant", "whale", "shark")
    await seed_village("whale")
    assert (await client.post(URL, json={"nickname": "ant"}, headers=as_("ant"))).status_code == 422
    assert (await client.post(URL, json={"nickname": "nobody"}, headers=as_("ant"))).status_code == 404
    assert (await client.post(URL, json={"nickname": "whale"}, headers=as_("ant"))).status_code == 409  # no village
    assert (await client.post(URL, json={"nickname": "shark"}, headers=as_("whale"))).status_code == 404  # theirs


async def test_turns_tie_rematch_and_forfeit(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    assert (duel["status"], duel["turn"], len(duel["my_cards"])) == ("playing", "ant", 8)
    url = f"{URL}/{duel['id']}"
    assert (await client.delete(url, headers=as_("ant"))).status_code == 409  # started: forfeit instead
    # Same village, same cards: same stars, so the round is a tie.
    await set_cards(duel["id"], [*THREE, "war_outbreak"], THREE)

    assert (await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("whale"))).status_code == 409
    bad = {"card_codes": ["war_outbreak", "pandemic", "midterm_ai_rout_2026"]}  # the last is not in ant's hand
    assert (await client.post(f"{url}/attack", json=bad, headers=as_("ant"))).status_code == 409
    first = (await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("ant"))).json()
    assert (first["turn"], first["my_cards"], len(first["attacks"])) == ("whale", [], 1)
    attack = first["attacks"][0]
    assert attack["defender_id"] == "whale" and Decimal(attack["fee"]) > 0  # a duel attack pays like PvP
    assert (await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("ant"))).status_code == 409

    watched = (await client.get(url, headers=as_("whale"))).json()
    assert [card["code"] for card in watched["my_cards"]] == THREE and len(watched["attacks"]) == 1
    tied = (await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("whale"))).json()
    assert [attack["attacker_id"] for attack in tied["attacks"]] == ["ant", "whale"]
    assert tied["challenger_stars"] == tied["opponent_stars"]
    assert (tied["status"], tied["turn"], tied["winner"]) == ("tied", None, None)
    # Duel attacks show in the duel, not in the received-attacks list.
    assert (await client.get("/api/v1/attacks/received", headers=as_("whale"))).json() == []

    half = (await client.post(f"{url}/rematch", json={"again": True}, headers=as_("ant"))).json()
    assert (half["status"], half["challenger_rematch"], half["opponent_rematch"]) == ("tied", True, None)
    replay = (await client.post(f"{url}/rematch", json={"again": True}, headers=as_("whale"))).json()
    assert (replay["status"], replay["round"], replay["turn"], replay["attacks"]) == ("playing", 2, "ant", [])
    assert len(replay["my_cards"]) == 8 and replay["opponent_rematch"] is None

    gave_up = (await client.post(f"{url}/forfeit", headers=as_("whale"))).json()
    assert (gave_up["status"], gave_up["winner"], gave_up["forfeited_by"]) == ("done", "ant", "whale")
    assert (await client.get(URL, headers=as_("ant"))).json() == []
    # A finished duel no longer blocks a new one.
    assert (await client.post(URL, json={"nickname": "ant"}, headers=as_("whale"))).status_code == 201


async def test_refused_rematch_is_a_draw(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    url = f"{URL}/{duel['id']}"
    await set_cards(duel["id"], THREE, THREE)
    await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("ant"))
    await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("whale"))
    done = (await client.post(f"{url}/rematch", json={"again": False}, headers=as_("whale"))).json()
    assert (done["status"], done["winner"], done["opponent_rematch"], len(done["attacks"])) == ("done", None, False, 2)
    assert (await client.post(f"{url}/rematch", json={"again": True}, headers=as_("ant"))).status_code == 409


async def test_more_stars_wins(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    url = f"{URL}/{duel['id']}"
    other = ["war_outbreak", "brexit_vote", "svb_collapse"]
    await set_cards(duel["id"], THREE, other)
    await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("ant"))
    before = await cash(client, "ant")
    done = (await client.post(f"{url}/attack", json={"card_codes": other}, headers=as_("whale"))).json()
    assert (done["challenger_stars"], done["opponent_stars"]) == (0, 1)  # no noise, so the stars are fixed
    assert (done["status"], done["winner"], done["turn"]) == ("done", "whale", None)
    assert (await client.get(url, headers=as_("ant"))).json()["winner"] == "whale"  # both see the same result
    star = done["attacks"][1]
    assert (star["reward_stars"], star["loss_stars"]) == (1, 1) and Decimal(star["reward"]) > 0
    assert await cash(client, "ant") == before - Decimal(star["loss"])  # whale's star cost ant as in PvP


async def test_request_notifies_the_opponent(client, sent):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers=as_("whale"))
    duel = (await client.post(URL, json={"nickname": "whale"}, headers=as_("ant"))).json()
    [(device, message)] = sent
    assert device["endpoint"] == SUBSCRIPTION["endpoint"]
    assert message == {"title": "대전 요청이 왔어요", "body": "ant님이 1대1 대전을 신청했어요", "duel_id": duel["id"]}


async def test_accept_notifies_the_challenger(client, sent):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers=as_("ant"))
    duel = (await client.post(URL, json={"nickname": "whale"}, headers=as_("ant"))).json()
    assert sent == []  # ant asked, so only whale would hear about the request
    await client.post(f"{URL}/{duel['id']}/accept", headers=as_("whale"))
    [(device, message)] = sent
    assert device["endpoint"] == SUBSCRIPTION["endpoint"]
    assert message == {"title": "대전 요청을 수락했어요", "body": "whale님이 대전을 수락했어요. 먼저 공격하세요", "duel_id": duel["id"]}


async def test_cards_shown_one_by_one(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    url = f"{URL}/{duel['id']}"
    await set_cards(duel["id"], THREE, THREE)
    show = lambda code, order, who="ant": client.post(f"{url}/play", json={"card_code": code, "order": order}, headers=as_(who))  # noqa: E731
    assert (await show(THREE[0], 0, "whale")).status_code == 409  # not whale's turn
    assert (await show("war_outbreak", 0)).status_code == 409  # not in ant's hand
    assert (await show(THREE[0], 1)).status_code == 422  # nothing shown before it
    await show(THREE[0], 0)
    assert (await show(THREE[0], 1)).status_code == 422  # the same card twice
    await show(THREE[1], 1)
    assert (await client.get(url, headers=as_("whale"))).json()["played"] == THREE[:2]  # the other player sees them
    assert (await show(THREE[2], 0)).json()["played"] == [THREE[2]]  # starting over replaces what came after
    done = (await client.post(f"{url}/attack", json={"card_codes": THREE}, headers=as_("ant"))).json()
    assert (done["turn"], done["played"]) == ("whale", [])  # the attack settles the turn and clears them
