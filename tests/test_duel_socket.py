"""GET /duels/{id}/ws. Plain (not anyio) tests: Starlette's TestClient drives the socket from its own thread,
so the database is a file with no pooled connections, usable from any event loop."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

from app.api.routes import duels
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from tests.test_api import seed_village
from tests.test_duels import give_cash
from tests.test_friends import add_players, as_

URL = "/api/v1/duels"


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "local")
    monkeypatch.setattr(duels, "LOOK_SECONDS", 0)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def test_db():
        async with sessions() as session:
            yield session

    async def setup():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await add_players("ant", "whale", "shark")
        for name in ("ant", "whale"):
            await seed_village(name)
        await give_cash("ant", "whale")

    app.dependency_overrides[get_db] = test_db
    asyncio.run(setup())
    yield TestClient(app)  # no `with`: the app's startup (price feeds) is not needed here
    app.dependency_overrides.clear()


def started(http):
    duel = http.post(URL, json={"nickname": "whale"}, headers=as_("ant")).json()
    assert http.post(f"{URL}/{duel['id']}/accept", headers=as_("whale")).status_code == 200
    return f"{URL}/{duel['id']}"


def test_socket_says_when_the_duel_changes(http):
    url = started(http)
    with http.websocket_connect(f"{url}/ws") as socket:
        socket.send_json({"debug_user": "whale"})
        assert socket.receive_json() == {"type": "changed"}  # on joining
        # ant opens the duel: ant's first minute starts, and whale hears of it.
        assert http.get(url, headers=as_("ant")).json()["turn_deadline"] is not None
        assert socket.receive_json() == {"type": "changed"}
        card = http.get(url, headers=as_("ant")).json()["my_cards"][0]["code"]
        assert http.post(f"{url}/attack", json={"card_code": card}, headers=as_("ant")).status_code == 200
        assert socket.receive_json() == {"type": "changed"}
        assert http.get(url, headers=as_("whale")).json()["turn"] == "whale"


def test_socket_passes_a_missed_turn_on_time(http, monkeypatch):
    monkeypatch.setattr(duels, "TURN_SECONDS", 1)
    monkeypatch.setattr(duels, "TURN_GRACE_SECONDS", 0)
    url = started(http)
    with http.websocket_connect(f"{url}/ws") as socket:
        socket.send_json({"debug_user": "ant"})  # ant attacks first, so this starts the clock
        assert socket.receive_json() == {"type": "changed"}
        assert socket.receive_json() == {"type": "changed"}  # about a second later, with no request
        assert http.get(url, headers=as_("ant")).json()["turn"] == "whale"


def test_socket_refuses_strangers(http):
    url = started(http)
    for hello, code in [({"token": "not-a-token"}, 4401), ({"nope": 1}, 4401), ({"debug_user": "shark"}, 4404)]:
        with http.websocket_connect(f"{url}/ws") as socket:
            socket.send_json(hello)
            with pytest.raises(WebSocketDisconnect) as closed:
                socket.receive_json()
            assert closed.value.code == code
