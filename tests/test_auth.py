import pytest

from app.core.config import settings

pytestmark = pytest.mark.anyio

ENTER = "/api/v1/auth/enter"


async def test_nickname_and_pin_sign_in_works_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    first = await client.post(ENTER, json={"nickname": "개미왕", "pin": "1234"})
    assert first.status_code == 200, first.text
    assert first.json()["created"] is True

    again = await client.post(ENTER, json={"nickname": "개미왕", "pin": "1234"})
    assert again.json()["created"] is False
    token = again.json()["token"]

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json() == {"nickname": "개미왕", "icon": None}
    # The newer sign-in replaced the first token.
    old = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first.json()['token']}"})
    assert old.status_code == 401


async def test_wrong_pin_rejected_then_locked(client):
    await client.post(ENTER, json={"nickname": "player1", "pin": "1234"})
    for _ in range(5):
        assert (await client.post(ENTER, json={"nickname": "player1", "pin": "0000"})).status_code == 401
    # Locked now, even with the right PIN.
    assert (await client.post(ENTER, json={"nickname": "player1", "pin": "1234"})).status_code == 429


@pytest.mark.parametrize(
    "body",
    [
        {"nickname": "a", "pin": "1234"},
        {"nickname": "dev-yourname", "pin": "1234"},
        {"nickname": "player1", "pin": "12345"},
        {"nickname": "player1", "pin": "abcd"},
    ],
)
async def test_bad_nickname_or_pin_shape_rejected(client, body):
    assert (await client.post(ENTER, json=body)).status_code == 422


async def test_signing_in_again_ends_a_cached_token(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    first = (await client.post(ENTER, json={"nickname": "캐시왕", "pin": "1234"})).json()["token"]
    old = {"Authorization": f"Bearer {first}"}
    assert (await client.get("/api/v1/auth/me", headers=old)).status_code == 200  # now cached
    await client.post(ENTER, json={"nickname": "캐시왕", "pin": "1234"})
    assert (await client.get("/api/v1/auth/me", headers=old)).status_code == 401
