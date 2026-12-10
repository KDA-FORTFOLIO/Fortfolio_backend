"""Who is watching which duel over GET /duels/{id}/ws, so a change reaches them at once (2026-12-10).

A change only says "look again"; the app then reads GET /duels/{id} as before, so the socket carries no state.
shortcut: listeners live in this process only (the Dockerfile runs one uvicorn); with several workers or
instances, relay changed() between them (Postgres LISTEN/NOTIFY on a direct connection) before scaling out.
"""

import asyncio
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

_listeners: dict[UUID, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = defaultdict(set)


@contextmanager
def listen(duel_id: UUID) -> Iterator[asyncio.Event]:
    """An event set whenever the duel changes, for as long as the block runs."""
    listener = (asyncio.get_running_loop(), asyncio.Event())
    _listeners[duel_id].add(listener)
    try:
        yield listener[1]
    finally:
        _listeners[duel_id].discard(listener)
        if not _listeners[duel_id]:
            del _listeners[duel_id]


def changed(duel_id: UUID) -> None:
    """Wake every listener of the duel; safe from any thread or event loop."""
    try:
        here = asyncio.get_running_loop()
    except RuntimeError:
        here = None
    for loop, event in list(_listeners.get(duel_id, ())):
        if loop is here:
            event.set()  # at once, so a listener that clears right after is not woken late
        else:
            loop.call_soon_threadsafe(event.set)
