"""1:1 duels (2026-12-09). Anyone may challenge anyone. Each player is dealt 8 cards for the other's village
(like a raid hand, app/services/raid_hand.py) and plays 3, one card a turn, taking turns on the other's
village: challenger, opponent, challenger, ... (2026-12-10). Each card is a
one-card PvP attack (star rewards and losses, daily caps); the attack fee is paid once a round, on a player's
first card, so a round costs what one 3-card attack does. More stars wins. Each turn has one minute: a player
who plays no card in time loses that turn (no attack, no stars; their cards stay in hand). A tie asks both "play again?" and replays (same order, new cards) only
when both say yes. A player can also forfeit. The app keeps GET /duels/{id}/ws open on the duel screen and
reads GET /duels/{id} each time it says the duel changed (2026-12-10; before, it polled every 2-3 seconds).
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import (
    APIRouter, BackgroundTasks, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect, status,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.routes.game import (
    ATTACK_CARDS, _attack_view, _card_or_404, _card_view, _saved_portfolio, deal_for_village, notify,
    settle_attack,
)
from app.core.auth import current_user_id, user_for_token
from app.core.config import settings
from app.db.models import Attack, Duel, Player
from app.db.session import get_db
from app.schemas.auth import NICKNAME_PATTERN
from app.schemas.game import AttackView, CardView
from app.services import duel_hub
from app.services.economy import lock_village
from app.stress.bundle import Bundle, get_bundle

router = APIRouter(prefix="/duels", tags=["duels"])

TURN_SECONDS = 60
# Extra time the server allows past the deadline the app shows, for a card sent in the last second.
TURN_GRACE_SECONDS = 3
# Before a round's first minute: time for both players to look over the other's village (the app shows no clock).
LOOK_SECONDS = 10
# How long a new socket has to send its token.
SOCKET_HELLO_SECONDS = 10


class DuelRequestInput(BaseModel):
    nickname: str = Field(pattern=NICKNAME_PATTERN)


class DuelAttackInput(BaseModel):
    # One card from my_cards.
    card_code: str


class RematchInput(BaseModel):
    again: bool


class DuelSummaryView(BaseModel):
    id: UUID
    # The challenger asked for the duel and attacks first.
    challenger: str
    challenger_icon: str | None
    opponent: str
    opponent_icon: str | None
    # pending: asked, not accepted. playing: attacks under way. tied: waiting for both "play again?" answers.
    status: Literal["pending", "playing", "tied", "done"]
    round: int
    # Whose attack is next while playing; null otherwise.
    turn: str | None
    # When the turn passes with no stars if no card is played; null unless playing.
    turn_deadline: datetime | None
    # Seconds from this response to turn_deadline, so the app need not trust the phone's clock.
    turn_seconds_left: float | None
    created_at: datetime


class DuelView(DuelSummaryView):
    # Stars of this round's attacks.
    challenger_stars: int
    opponent_stars: int
    # Set when done; null when done as a draw (a rematch refused).
    winner: str | None
    forfeited_by: str | None
    challenger_rematch: bool | None
    opponent_rematch: bool | None
    # My cards not yet played this round; empty before accepting and once my turns are used up.
    my_cards: list[CardView]
    # My turns still to come this round (3 at the start); a missed turn uses one up.
    my_turns_left: int
    # This round's attacks (one card each) in the order played: challenger, opponent, challenger, ...
    attacks: list[AttackView]


def _turns_left(duel: Duel, user_id: str) -> int:
    """Turns taken alternate from the challenger: 0, 2, 4 are theirs; 1, 3, 5 the opponent's."""
    if duel.status != "playing":
        return 0
    taken = (duel.turn_count + 1) // 2 if user_id == duel.challenger_id else duel.turn_count // 2
    return ATTACK_CARDS - taken


def _turn(duel: Duel) -> str | None:
    if duel.status != "playing":
        return None
    return duel.challenger_id if duel.turn_count % 2 == 0 else duel.opponent_id


def _started(duel: Duel) -> datetime:
    started = duel.turn_started_at or duel.created_at
    return started if started.tzinfo else started.replace(tzinfo=timezone.utc)  # SQLite drops the zone


async def _end_turn(db: AsyncSession, duel: Duel) -> None:
    """After a card or a missed turn: settle the round once the opponent's third turn is over."""
    duel.turn_started_at = datetime.now(timezone.utc)
    duel.turn_count += 1
    if duel.turn_count < 2 * ATTACK_CARDS:
        return
    stars = {duel.challenger_id: 0, duel.opponent_id: 0}
    for attack in await _round_attacks(db, duel):
        stars[attack.attacker_id] += attack.stars
    mine, theirs = stars[duel.challenger_id], stars[duel.opponent_id]
    if mine == theirs:
        duel.status = "tied"
    else:
        duel.status = "done"
        duel.winner_id = duel.challenger_id if mine > theirs else duel.opponent_id


async def _pass_missed_turns(db: AsyncSession, duel: Duel, user_id: str) -> None:
    """Turns whose minute is up pass with no attack and no stars. Checked whenever the duel is read or played,
    so no timer runs on the server; each missed turn starts the next one's minute.

    A round's first minute starts only once the player who attacks first opens the duel (turn_started_at is
    None until then), so a challenger who comes in late still gets the whole minute. The other player is
    already in by then (accepting opens the duel), so both then get LOOK_SECONDS to look before it runs.
    """
    if duel.turn_started_at is None:
        if _turn(duel) != user_id:
            return
        duel.turn_started_at = datetime.now(timezone.utc) + timedelta(seconds=LOOK_SECONDS)
    while _turn(duel) is not None:
        started = _started(duel)
        if datetime.now(timezone.utc) <= started + timedelta(seconds=TURN_SECONDS + TURN_GRACE_SECONDS):
            return
        await _end_turn(db, duel)
        duel.turn_started_at = started + timedelta(seconds=TURN_SECONDS)


def _side(duel: Duel, user_id: str) -> str:
    return "challenger" if user_id == duel.challenger_id else "opponent"


def _other(duel: Duel, user_id: str) -> str:
    return duel.opponent_id if user_id == duel.challenger_id else duel.challenger_id


async def _icons(db: AsyncSession, names: set[str]) -> dict[str, str | None]:
    return dict((await db.execute(select(Player.nickname, Player.icon).where(Player.nickname.in_(names)))).all())


def _summary(duel: Duel, icons: dict[str, str | None]) -> dict:
    # null while the first attacker has not opened the duel yet: the minute has not started
    deadline = _started(duel) + timedelta(seconds=TURN_SECONDS) if _turn(duel) and duel.turn_started_at else None
    return dict(
        id=duel.id,
        challenger=duel.challenger_id,
        challenger_icon=icons.get(duel.challenger_id),
        opponent=duel.opponent_id,
        opponent_icon=icons.get(duel.opponent_id),
        status=duel.status,
        round=duel.round,
        turn=_turn(duel),
        turn_deadline=deadline,
        turn_seconds_left=(deadline - datetime.now(timezone.utc)).total_seconds() if deadline else None,
        created_at=duel.created_at,
    )


async def _round_attacks(db: AsyncSession, duel: Duel) -> list[Attack]:
    attacks = await db.scalars(
        select(Attack)
        .where(Attack.duel_id == duel.id, Attack.duel_round == duel.round)
        .options(selectinload(Attack.card_results), selectinload(Attack.broken_buildings))
        .execution_options(populate_existing=True)
    )
    return sorted(attacks, key=lambda attack: attack.attacked_at)


async def _view(db: AsyncSession, bundle: Bundle, duel: Duel, user_id: str) -> DuelView:
    attacks = await _round_attacks(db, duel)
    stars = {duel.challenger_id: 0, duel.opponent_id: 0}
    for attack in attacks:
        stars[attack.attacker_id] += attack.stars
    codes = getattr(duel, f"{_side(duel, user_id)}_cards") or []
    if _turns_left(duel, user_id) <= 0:
        codes = []
    return DuelView(
        **_summary(duel, await _icons(db, {duel.challenger_id, duel.opponent_id})),
        challenger_stars=stars[duel.challenger_id],
        opponent_stars=stars[duel.opponent_id],
        winner=duel.winner_id,
        forfeited_by=duel.forfeited_by,
        challenger_rematch=duel.challenger_rematch,
        opponent_rematch=duel.opponent_rematch,
        my_turns_left=_turns_left(duel, user_id),
        my_cards=[_card_view(bundle, bundle.card(code)) for code in codes if bundle.card(code) is not None],
        attacks=[_attack_view(attack) for attack in attacks],
    )


async def _my_duel(db: AsyncSession, duel_id: UUID, user_id: str, *, state: str | None = None) -> Duel:
    """The duel, locked so two moves on it run in turn, with missed turns passed; 404 unless I play in it,
    409 unless it is in `state`. A caller that changes nothing else still commits, to keep the passed turns.
    """
    # populate_existing: a socket keeps its session open, and the other player may have moved meanwhile.
    duel = await db.get(Duel, duel_id, with_for_update=True, populate_existing=True)
    if duel is None or user_id not in {duel.challenger_id, duel.opponent_id}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Duel not found")
    await _pass_missed_turns(db, duel, user_id)
    if state is not None and duel.status != state:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Duel is {duel.status}, not {state}")
    return duel


async def _open(db: AsyncSession, duel_id: UUID, user_id: str) -> Duel:
    """What GET and the socket do on reading a duel: pass missed turns (or start the first attacker's minute)
    and tell everyone watching if that moved it."""
    duel = await _my_duel(db, duel_id, user_id)
    moved = db.is_modified(duel)
    await db.commit()
    if moved:
        duel_hub.changed(duel.id)
    return duel


async def _attacked_this_round(db: AsyncSession, duel: Duel, user_id: str) -> bool:
    """The fee is paid on my first attack of the round, even when a missed turn came before it."""
    return bool(
        await db.scalar(
            select(func.count(Attack.id)).where(
                Attack.duel_id == duel.id, Attack.duel_round == duel.round, Attack.attacker_id == user_id
            )
        )
    )


async def _has_village(db: AsyncSession, owner_id: str) -> bool:
    portfolio = await _saved_portfolio(db, owner_id)
    return portfolio is not None and bool(portfolio.holdings)


async def _deal(db: AsyncSession, duel: Duel, bundle: Bundle) -> None:
    """Each player's 8 are dealt for the other's village, like a raid hand (app/services/raid_hand.py)."""
    duel.challenger_cards = deal_for_village(bundle, await _saved_portfolio(db, duel.opponent_id))
    duel.opponent_cards = deal_for_village(bundle, await _saved_portfolio(db, duel.challenger_id))
    duel.turn_started_at = None  # the first attacker's minute starts when they open the duel
    duel.turn_count = 0
    duel.status = "playing"


@router.get("", response_model=list[DuelSummaryView])
async def my_duels(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Duels not yet done that I am in, newest first. A pending one where I am the opponent is a request to me."""
    duels = list(
        await db.scalars(
            select(Duel)
            .where(or_(Duel.challenger_id == user_id, Duel.opponent_id == user_id), Duel.status != "done")
            .order_by(Duel.created_at.desc())
        )
    )
    icons = await _icons(db, {name for duel in duels for name in (duel.challenger_id, duel.opponent_id)})
    return [DuelSummaryView(**_summary(duel, icons)) for duel in duels]


@router.post("", response_model=DuelView, status_code=201)
async def challenge(
    payload: DuelRequestInput,
    background: BackgroundTasks,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Ask a player for a duel; I attack first once they accept."""
    other = payload.nickname
    if other == user_id:
        raise HTTPException(422, "You cannot duel yourself")
    if await db.get(Player, other) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Player not found")
    # shortcut: locks only my row, so two players asking each other at the same instant get two duels.
    await db.get(Player, user_id, with_for_update=True)
    if not await _has_village(db, user_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Build a village before asking for a duel")
    if not await _has_village(db, other):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Target's saved village was not found")
    pair = {user_id, other}
    if await db.scalar(
        select(Duel.id).where(Duel.challenger_id.in_(pair), Duel.opponent_id.in_(pair), Duel.status != "done")
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already asked or dueling this player")
    duel = Duel(challenger_id=user_id, opponent_id=other, status="pending", round=1)
    db.add(duel)
    await db.commit()
    await notify(
        db, background, other,
        {"title": "대전 요청이 왔어요", "body": f"{user_id}님이 1대1 대전을 신청했어요", "duel_id": str(duel.id)},
    )
    return await _view(db, bundle, duel, user_id)


@router.get("/{duel_id}", response_model=DuelView)
async def get_duel(
    duel_id: UUID,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    return await _view(db, bundle, await _open(db, duel_id, user_id), user_id)


@router.post("/{duel_id}/accept", response_model=DuelView)
async def accept(
    duel_id: UUID,
    background: BackgroundTasks,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Accept a request to me; the challenger gets a push, as they attack first."""
    duel = await _my_duel(db, duel_id, user_id, state="pending")
    if user_id != duel.opponent_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No duel request to you")
    await _deal(db, duel, bundle)
    await db.commit()
    duel_hub.changed(duel.id)
    await notify(
        db, background, duel.challenger_id,
        {"title": "대전 요청을 수락했어요", "body": f"{user_id}님이 대전을 수락했어요. 먼저 공격하세요", "duel_id": str(duel.id)},
    )
    return await _view(db, bundle, duel, user_id)


@router.delete("/{duel_id}", status_code=204)
async def refuse_or_cancel(duel_id: UUID, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Refuse a request sent to me, or cancel one I sent. A started duel can only be forfeited."""
    duel = await _my_duel(db, duel_id, user_id, state="pending")
    await db.delete(duel)
    await db.commit()
    duel_hub.changed(duel_id)  # GET /duels/{id} is 404 from now on


@router.post("/{duel_id}/attack", response_model=DuelView)
async def attack(
    duel_id: UUID,
    payload: DuelAttackInput,
    request: Request,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """My turn: one of my cards on the other player's village. The opponent's third card settles the round."""
    duel = await _my_duel(db, duel_id, user_id, state="playing")
    if _turn(duel) != user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Not your turn")
    if _started(duel) > datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_409_CONFLICT, "Still looking over the villages")
    card = _card_or_404(bundle, payload.card_code)
    side = _side(duel, user_id)
    hand = getattr(duel, f"{side}_cards")
    if card.code not in hand:
        raise HTTPException(status.HTTP_409_CONFLICT, "Card is not in your duel hand")
    other = _other(duel, user_id)
    # Same lock order as POST /attacks; 404 if they sold everything since the request (forfeit is the way out).
    villages = {owner: await lock_village(db, owner) for owner in sorted([user_id, other])}
    await settle_attack(
        db, request, bundle, [card], villages, user_id, other,
        charge_fee=not await _attacked_this_round(db, duel, user_id), duel_id=duel.id, duel_round=duel.round,
    )
    setattr(duel, f"{side}_cards", [code for code in hand if code != card.code])  # a new list, so it is saved
    await _end_turn(db, duel)
    await db.commit()
    duel_hub.changed(duel.id)
    return await _view(db, bundle, duel, user_id)


@router.post("/{duel_id}/rematch", response_model=DuelView)
async def rematch(
    duel_id: UUID,
    payload: RematchInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """After a tie: again=false ends it as a draw; when both say true, a new round starts with new cards."""
    duel = await _my_duel(db, duel_id, user_id, state="tied")
    setattr(duel, f"{_side(duel, user_id)}_rematch", payload.again)
    if not payload.again:
        duel.status = "done"
    elif duel.challenger_rematch and duel.opponent_rematch:
        duel.round += 1
        duel.challenger_rematch = duel.opponent_rematch = None
        await _deal(db, duel, bundle)
    await db.commit()
    duel_hub.changed(duel.id)
    return await _view(db, bundle, duel, user_id)


@router.post("/{duel_id}/forfeit", response_model=DuelView)
async def forfeit(
    duel_id: UUID,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Give up a duel under way: the other player wins."""
    duel = await _my_duel(db, duel_id, user_id, state="playing")
    duel.status = "done"
    duel.winner_id = _other(duel, user_id)
    duel.forfeited_by = user_id
    await db.commit()
    duel_hub.changed(duel.id)
    return await _view(db, bundle, duel, user_id)


async def _socket_user(websocket: WebSocket, db: AsyncSession) -> str | None:
    """The first message names the player: {"token": "..."} from POST /auth/enter (not in the URL, so it stays
    out of access logs), or {"debug_user": "..."} where X-Debug-User-ID is allowed."""
    try:
        hello = await asyncio.wait_for(websocket.receive_json(), SOCKET_HELLO_SECONDS)
    except (TimeoutError, ValueError):
        return None
    if not isinstance(hello, dict):
        return None
    if isinstance(hello.get("token"), str):
        user_id = await user_for_token(db, hello["token"])
        await db.rollback()
        return user_id
    if settings.debug_identity_enabled and isinstance(hello.get("debug_user"), str):
        return hello["debug_user"]
    return None


async def _seconds_to_deadline(db: AsyncSession, duel_id: UUID) -> float | None:
    """How long until the turn on the clock may be passed; None while no clock runs."""
    duel = await db.get(Duel, duel_id, populate_existing=True)
    running = duel is not None and _turn(duel) is not None and duel.turn_started_at is not None
    deadline = _started(duel) + timedelta(seconds=TURN_SECONDS + TURN_GRACE_SECONDS) if running else None
    await db.rollback()  # ends the read, so the socket holds no transaction while it waits
    if deadline is None:
        return None
    return max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds()) + 0.1  # just past it


async def _drain(websocket: WebSocket) -> None:
    """Read and ignore what the app sends (a keep-alive, say) until it disconnects."""
    while True:
        await websocket.receive_text()


@router.websocket("/{duel_id}/ws")
async def duel_socket(websocket: WebSocket, duel_id: UUID, db: AsyncSession = Depends(get_db)):
    """Sends {"type": "changed"} once on joining and whenever the duel changes; the app then reads
    GET /duels/{id}.

    Close codes: 4401 no valid first message, 4404 not my duel (or it was refused or cancelled). While a turn's
    clock runs this socket also passes the turn when its minute is up, so the change goes out on time with no
    request; without a socket open the next GET passes it, as before.
    """
    await websocket.accept()
    try:
        user_id = await _socket_user(websocket, db)
        if user_id is None:
            await websocket.close(code=4401)
            return
        with duel_hub.listen(duel_id) as changed:
            try:
                await _open(db, duel_id, user_id)  # opening the duel, as GET does
            except HTTPException:
                await websocket.close(code=4404)
                return
            changed.clear()  # opening may have moved it; the first message below covers that too
            await websocket.send_json({"type": "changed"})  # read it now: covers what moved before this socket
            receiver = asyncio.create_task(_drain(websocket))
            try:
                while True:
                    waiter = asyncio.create_task(changed.wait())
                    done, _ = await asyncio.wait(
                        {waiter, receiver},
                        timeout=await _seconds_to_deadline(db, duel_id),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    waiter.cancel()
                    if receiver in done:
                        return  # the app went away
                    if waiter in done:
                        changed.clear()
                        await websocket.send_json({"type": "changed"})
                        continue
                    try:
                        await _open(db, duel_id, user_id)  # time is up: pass the turn, which wakes us all
                    except HTTPException:
                        await websocket.close(code=4404)
                        return
            finally:
                receiver.cancel()
                if receiver.done() and not receiver.cancelled():
                    receiver.exception()  # the disconnect it ended with; read so asyncio does not warn
    except WebSocketDisconnect:
        pass
