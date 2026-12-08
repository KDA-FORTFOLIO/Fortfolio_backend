import json

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.services import push
from tests.test_api import ATTACKER, DEFENDER, give_hand, seed_village

pytestmark = pytest.mark.anyio

SUBSCRIPTION = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "expirationTime": None, "keys": {"p256dh": "p", "auth": "a"}}
# A throwaway key made for this test; never used on a server.
TEST_KEY = "VJ6yYD0cXkZ1Qp2wS3nR8uT4vB5mH7gK9aL0eF1dC2I"


@pytest.fixture
def sent(monkeypatch):
    """Notifications the server tried to send, instead of calling a push service."""
    monkeypatch.setattr(settings, "vapid_private_key", SecretStr(TEST_KEY))
    calls = []
    monkeypatch.setattr(push, "webpush", lambda subscription, data, **_: calls.append((subscription, json.loads(data))))
    return calls


async def attack(client):
    await give_hand("attacker", "pandemic")
    response = await client.post("/api/v1/attacks", json={"defender_id": "defender", "card_code": "pandemic"}, headers=ATTACKER)
    assert response.status_code == 201, response.text
    return response.json()


async def test_attack_notifies_the_device_the_defender_is_signed_in_on(client, sent):
    await seed_village("defender")
    await attack(client)
    assert sent == []  # no device yet

    saved = await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers=DEFENDER)
    assert saved.json() == {"subscribed": True}, saved.text
    made = await attack(client)
    (subscription, message), = sent
    assert subscription == {"endpoint": SUBSCRIPTION["endpoint"], "keys": SUBSCRIPTION["keys"]}
    assert message["attack_id"] == made["id"]
    assert message["body"].startswith("attacker님이 ")

    # Someone else signs in on the same phone: it stops notifying the defender.
    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers={"X-Debug-User-ID": "sibling"})
    await attack(client)
    assert len(sent) == 1

    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers=DEFENDER)
    assert (await client.delete("/api/v1/push/subscription", headers=DEFENDER)).json() == {"subscribed": False}
    await attack(client)
    assert len(sent) == 1


async def test_signing_in_elsewhere_stops_the_old_device(client, sent):
    enter = {"nickname": "defender", "pin": "1234"}
    token = (await client.post("/api/v1/auth/enter", json=enter)).json()["token"]
    await seed_village("defender")
    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers={"Authorization": f"Bearer {token}"})
    await attack(client)
    assert len(sent) == 1

    await client.post("/api/v1/auth/enter", json=enter)
    await attack(client)
    assert len(sent) == 1


async def test_a_failed_push_does_not_fail_the_attack(client, sent, monkeypatch):
    def broken(*_, **__):
        raise RuntimeError("push service is down")

    monkeypatch.setattr(push, "webpush", broken)
    await seed_village("defender")
    await client.put("/api/v1/push/subscription", json=SUBSCRIPTION, headers=DEFENDER)
    await attack(client)


@pytest.mark.parametrize("endpoint", [
    "https://evil.example/hook",
    "https://fcm.googleapis.com.evil.example/fcm/send/abc",
    "http://fcm.googleapis.com/fcm/send/abc",
    "https://169.254.169.254/latest/meta-data",
])
async def test_only_real_push_services_are_accepted(client, endpoint):
    response = await client.put("/api/v1/push/subscription", json={**SUBSCRIPTION, "endpoint": endpoint}, headers=DEFENDER)
    assert response.status_code == 422


async def test_public_key_comes_from_the_private_key(client, monkeypatch):
    monkeypatch.setattr(settings, "vapid_private_key", None)
    assert (await client.get("/api/v1/push/key")).status_code == 503
    monkeypatch.setattr(settings, "vapid_private_key", SecretStr(TEST_KEY))
    key = (await client.get("/api/v1/push/key")).json()["public_key"]
    assert len(key) == 87 and key.startswith("B")  # 65-byte uncompressed P-256 point, base64url


def test_push_skips_the_servers_proxy(monkeypatch):
    """HTTPS_PROXY on the server is the Kiwoom-only proxy; a push sent through it is refused."""
    monkeypatch.setattr(settings, "vapid_private_key", SecretStr(TEST_KEY))
    used = []
    monkeypatch.setattr(push, "webpush", lambda *_, requests_session, **__: used.append(requests_session.trust_env))
    push.send(SUBSCRIPTION, {})
    assert used == [False]
