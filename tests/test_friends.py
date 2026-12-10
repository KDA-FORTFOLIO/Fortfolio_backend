import pytest

from app.db.models import Player
from app.db.session import get_db
from app.main import app
from tests.test_api import THREE, attack_body, give_hand, seed_village
from tests.test_push import SUBSCRIPTION, sent  # noqa: F401  (fixture)

pytestmark = pytest.mark.anyio


def as_(name):
    return {"X-Debug-User-ID": name}


async def add_players(*names):
    sessions = app.dependency_overrides[get_db]()
    db = await anext(sessions)
    db.add_all([Player(nickname=name, pin_hash="x", failed_attempts=0) for name in names])
    await db.commit()
    await sessions.aclose()


async def friends_of(client, name):
    body = (await client.get("/api/v1/friends", headers=as_(name))).json()
    return {group: [row["nickname"] for row in rows] for group, rows in body.items()}


async def test_icon_is_saved_and_shown(client):
    await add_players("ant", "whale")
    assert (await client.get("/api/v1/auth/me", headers=as_("ant"))).json() == {"nickname": "ant", "icon": None}
    saved = await client.put("/api/v1/profile/me", json={"icon": "battle"}, headers=as_("ant"))
    assert saved.json() == {"nickname": "ant", "icon": "battle"}
    assert (await client.get("/api/v1/auth/me", headers=as_("ant"))).json()["icon"] == "battle"
    assert (await client.put("/api/v1/profile/me", json={"icon": "<svg>"}, headers=as_("ant"))).status_code == 422
    assert (await client.put("/api/v1/profile/me", json={"icon": "house"}, headers=as_("dev-x"))).status_code == 404

    await seed_village("whale")
    await give_hand("ant", *THREE)
    await client.post("/api/v1/attacks", json=attack_body("whale"), headers=as_("ant"))
    [received] = (await client.get("/api/v1/attacks/received", headers=as_("whale"))).json()
    assert received["attacker_icon"] == "battle"


async def test_request_accept_and_remove(client):
    await add_players("ant", "whale", "shark")
    await seed_village("whale")
    assert (await client.post("/api/v1/friends", json={"nickname": "whale"}, headers=as_("ant"))).json() == {"status": "requested"}
    assert (await client.post("/api/v1/friends", json={"nickname": "whale"}, headers=as_("ant"))).status_code == 409
    assert await friends_of(client, "ant") == {"friends": [], "incoming": [], "outgoing": ["whale"]}
    assert await friends_of(client, "whale") == {"friends": [], "incoming": ["ant"], "outgoing": []}
    assert (await client.post("/api/v1/friends/ant/accept", headers=as_("shark"))).status_code == 404
    assert (await client.post("/api/v1/friends/whale/accept", headers=as_("ant"))).status_code == 404  # my own request

    assert (await client.post("/api/v1/friends/ant/accept", headers=as_("whale"))).json() == {"status": "friends"}
    body = (await client.get("/api/v1/friends", headers=as_("ant"))).json()
    assert body["friends"] == [{"nickname": "whale", "icon": None, "buildings": 3}]
    assert (await client.delete("/api/v1/friends/whale?pending=true", headers=as_("ant"))).status_code == 409
    assert (await client.delete("/api/v1/friends/whale", headers=as_("ant"))).json() == {"status": "removed"}
    assert await friends_of(client, "whale") == {"friends": [], "incoming": [], "outgoing": []}
    assert (await client.delete("/api/v1/friends/whale", headers=as_("ant"))).status_code == 404

    # Asking someone who already asked me makes us friends; refusing removes the request.
    await client.post("/api/v1/friends", json={"nickname": "ant"}, headers=as_("shark"))
    assert (await client.post("/api/v1/friends", json={"nickname": "shark"}, headers=as_("ant"))).json() == {"status": "friends"}
    await client.post("/api/v1/friends", json={"nickname": "ant"}, headers=as_("whale"))
    assert (await client.delete("/api/v1/friends/whale?pending=true", headers=as_("ant"))).json() == {"status": "removed"}
    assert await friends_of(client, "ant") == {"friends": ["shark"], "incoming": [], "outgoing": []}


async def test_request_rejections(client):
    await add_players("ant")
    assert (await client.post("/api/v1/friends", json={"nickname": "ant"}, headers=as_("ant"))).status_code == 422
    assert (await client.post("/api/v1/friends", json={"nickname": "nobody"}, headers=as_("ant"))).status_code == 404
    assert (await client.post("/api/v1/friends", json={"nickname": "a b"}, headers=as_("ant"))).status_code == 422


async def test_request_and_accept_notify(client, sent):
    await add_players("ant", "whale", "shark")
    for name in ("ant", "whale"):
        device = {**SUBSCRIPTION, "endpoint": f"{SUBSCRIPTION['endpoint']}-{name}"}  # one device each
        await client.put("/api/v1/push/subscription", json=device, headers=as_(name))
    await client.post("/api/v1/friends", json={"nickname": "whale"}, headers=as_("ant"))
    assert [message for _, message in sent] == [
        {"title": "친구 요청이 왔어요", "body": "ant님이 친구를 신청했어요", "friend": "ant"}
    ]
    await client.post("/api/v1/friends/ant/accept", headers=as_("whale"))
    assert sent[-1][1] == {"title": "친구 요청을 수락했어요", "body": "whale님과 친구가 됐어요", "friend": "whale"}
    # Asking back someone who already asked you makes you friends at once, and they hear about it.
    await client.post("/api/v1/friends", json={"nickname": "ant"}, headers=as_("shark"))  # shark has no device
    await client.post("/api/v1/friends", json={"nickname": "shark"}, headers=as_("ant"))
    assert len(sent) == 3 and sent[-1][1]["title"] == "친구 요청이 왔어요"  # only ant heard, about shark's request
    await client.post("/api/v1/friends", json={"nickname": "whale"}, headers=as_("shark"))
    await client.delete("/api/v1/friends/shark?pending=true", headers=as_("whale"))
    await client.post("/api/v1/friends", json={"nickname": "shark"}, headers=as_("whale"))
    await client.post("/api/v1/friends", json={"nickname": "whale"}, headers=as_("shark"))
    assert sent[-1][1] == {"title": "친구 요청을 수락했어요", "body": "shark님과 친구가 됐어요", "friend": "shark"}
