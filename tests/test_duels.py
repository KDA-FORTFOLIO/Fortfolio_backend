from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.api.routes import duels
from app.db.models import Duel
from app.db.session import get_db
from app.main import app
from app.services.economy import add_cash
from app.stress.bundle import get_bundle
from tests.test_api import THREE, seed_village
from tests.test_friends import add_players, as_
from tests.test_push import SUBSCRIPTION, sent  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio

URL = "/api/v1/duels"
NOT_DEALT = "midterm_ai_rout_2026"  # kept out of every test hand


@pytest.fixture(autouse=True)
def no_look_time(monkeypatch):
    """Most tests play right away; the look time has its own test."""
    monkeypatch.setattr(duels, "LOOK_SECONDS", 0)


async def set_cards(duel_id, challenger, opponent):
    """Put fixed cards in the dealt hands straight in the DB, keeping 8 (turns count the cards played)."""
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    duel = await db.get(Duel, UUID(duel_id))

    def hand(chosen):
        return [*chosen, *[card.code for card in get_bundle().cards if card.code not in {*chosen, NOT_DEALT}]][:8]

    duel.challenger_cards, duel.opponent_cards = hand(challenger), hand(opponent)
    await db.commit()
    await sessions.aclose()


async def turn_began(duel_id, seconds_ago):
    """Move the start of the current turn back, as if the player on turn had been waiting."""
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    duel = await db.get(Duel, UUID(duel_id))
    duel.turn_started_at = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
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


async def play(client, url, who, code):
    return await client.post(f"{url}/attack", json={"card_code": code}, headers=as_(who))


async def play_round(client, url, ant_cards, whale_cards):
    """ant (the challenger) and whale take turns, one card each; returns the last view."""
    for ant_card, whale_card in zip(ant_cards, whale_cards):
        assert (await play(client, url, "ant", ant_card)).status_code == 200
        last = await play(client, url, "whale", whale_card)
        assert last.status_code == 200, last.text
    return last.json()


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


async def test_turns_alternate_tie_rematch_and_forfeit(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    assert (duel["status"], duel["turn"], len(duel["my_cards"]), duel["my_turns_left"]) == ("playing", "ant", 8, 3)
    url = f"{URL}/{duel['id']}"
    assert (await client.delete(url, headers=as_("ant"))).status_code == 409  # started: forfeit instead
    # Same village, same cards: same stars, so the round is a tie.
    await set_cards(duel["id"], [*THREE, "us_downgrade"], THREE)

    assert (await play(client, url, "whale", THREE[0])).status_code == 409  # ant goes first
    assert (await play(client, url, "ant", NOT_DEALT)).status_code == 409  # not in ant's hand
    first = (await play(client, url, "ant", THREE[0])).json()
    assert (first["turn"], len(first["my_cards"]), len(first["attacks"])) == ("whale", 7, 1)
    attack = first["attacks"][0]
    assert attack["defender_id"] == "whale" and len(attack["card_results"]) == 1
    assert Decimal(attack["fee"]) > 0  # a duel pays like PvP: the fee once a round, on the first card
    assert (await play(client, url, "ant", THREE[1])).status_code == 409  # whale's turn now
    assert (await play(client, url, "ant", THREE[0])).status_code == 409  # and a played card has left the hand

    second = (await play(client, url, "whale", THREE[0])).json()
    assert (second["turn"], [a["attacker_id"] for a in second["attacks"]]) == ("ant", ["ant", "whale"])
    third = (await play(client, url, "ant", THREE[1])).json()
    assert Decimal(third["attacks"][2]["fee"]) == 0
    await play(client, url, "whale", THREE[1])
    last = (await play(client, url, "ant", THREE[2])).json()
    assert (last["turn"], last["my_cards"], last["my_turns_left"], last["status"]) == ("whale", [], 0, "playing")
    tied = (await play(client, url, "whale", THREE[2])).json()
    assert [a["attacker_id"] for a in tied["attacks"]] == ["ant", "whale"] * 3
    assert tied["challenger_stars"] == tied["opponent_stars"]
    assert (tied["status"], tied["turn"], tied["winner"], tied["my_cards"]) == ("tied", None, None, [])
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
    await play_round(client, url, THREE, THREE)
    done = (await client.post(f"{url}/rematch", json={"again": False}, headers=as_("whale"))).json()
    assert (done["status"], done["winner"], done["opponent_rematch"], len(done["attacks"])) == ("done", None, False, 6)
    assert (await client.post(f"{url}/rematch", json={"again": True}, headers=as_("ant"))).status_code == 409


async def test_more_stars_wins(client):
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    url = f"{URL}/{duel['id']}"
    other = ["us_downgrade", "brexit_vote", "svb_collapse"]
    await set_cards(duel["id"], THREE, other)
    before = await cash(client, "ant")
    done = await play_round(client, url, THREE, other)
    assert (done["challenger_stars"], done["opponent_stars"]) == (0, 1)  # no noise, so the stars are fixed
    assert (done["status"], done["winner"], done["turn"]) == ("done", "whale", None)
    assert (await client.get(url, headers=as_("ant"))).json()["winner"] == "whale"  # both see the same result
    [star] = [attack for attack in done["attacks"] if attack["stars"]]
    assert (star["reward_stars"], star["loss_stars"]) == (1, 1) and Decimal(star["reward"]) > 0
    ant_fee = sum(Decimal(a["fee"]) for a in done["attacks"] if a["attacker_id"] == "ant")
    assert await cash(client, "ant") == before - ant_fee - Decimal(star["loss"])  # whale's star cost ant as in PvP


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


async def test_each_hand_is_dealt_for_the_other_village(client):
    await add_players("ant", "whale")
    await seed_village("ant")
    await seed_village("whale", [("005930", "삼성전자", 10, 70000), ("000660", "SK하이닉스", 2, 200000)])
    duel = await start(client)
    # ant raids whale's semiconductor village: one semiconductor focus card, like GET /hand/me?target=whale
    codes = {card["code"] for card in duel["my_cards"]}
    assert len(codes) == 8 and len(codes & {"deepseek_2025", "memory_winter_2024", "us_fdpr_2024"}) == 1
    whale = (await client.get(f"{URL}/{duel['id']}", headers=as_("whale"))).json()
    assert len({card["code"] for card in whale["my_cards"]}) == 8


async def test_a_missed_minute_passes_the_turn(client, monkeypatch):
    monkeypatch.setattr(duels, "LOOK_SECONDS", 10)
    await add_players("ant", "whale")
    for name in ("ant", "whale"):
        await seed_village(name)
    duel = await start(client)
    url = f"{URL}/{duel['id']}"
    # The minute starts when ant, who attacks first, opens the duel; whale waiting in it does not start it.
    assert duel["turn_deadline"] is None
    assert (await client.get(url, headers=as_("whale"))).json()["turn_deadline"] is None
    duel = (await client.get(url, headers=as_("ant"))).json()
    deadline = datetime.fromisoformat(duel["turn_deadline"])
    left = (deadline - datetime.now(timezone.utc)).total_seconds()
    assert abs(duel["turn_seconds_left"] - left) < 5
    # 10 seconds to look over the villages, then the minute
    assert timedelta(seconds=65) < deadline - datetime.now(timezone.utc) <= timedelta(seconds=70)
    await set_cards(duel["id"], THREE, THREE)
    assert (await play(client, url, "ant", THREE[0])).status_code == 409  # no card while both look around

    await turn_began(duel["id"], 62)  # past the minute, inside the grace: still ant's turn
    assert (await client.get(url, headers=as_("whale"))).json()["turn"] == "ant"
    await turn_began(duel["id"], 64)
    passed = (await client.get(url, headers=as_("whale"))).json()
    assert (passed["turn"], passed["attacks"], len(passed["my_cards"])) == ("whale", [], 8)
    assert (await play(client, url, "ant", THREE[0])).status_code == 409  # too late
    view = (await client.get(url, headers=as_("ant"))).json()
    mine = view["my_cards"]
    assert (len(mine), view["my_turns_left"]) == (8, 2)  # the missed turn takes no card, but one of ant's 3 turns

    await play(client, url, "whale", THREE[0])
    ant_card = mine[0]["code"]
    first = (await play(client, url, "ant", ant_card)).json()
    assert Decimal(first["attacks"][-1]["fee"]) > 0  # ant's first attack of the round still pays the fee

    # Nobody plays for a long time: every remaining turn passes, one minute each, and the round ends.
    await turn_began(duel["id"], 60 * 10)
    over = (await client.get(url, headers=as_("ant"))).json()
    assert over["status"] in {"tied", "done"} and over["turn"] is None and over["turn_deadline"] is None
    assert len(over["attacks"]) == 2
