"""1:1 duels (2026-12-09). Anyone may challenge anyone. Each player is dealt 8 cards for the other's village
(like a raid hand, app/services/raid_hand.py) and plays 3, one card a turn, taking turns on the other's village: challenger, opponent, challenger, ... (2026-12-10). Each card is a
one-card PvP attack (star rewards and losses, daily caps); the attack fee is paid once a round, on a player's
first card, so a round costs what one 3-card attack does. More stars wins. A tie asks both "play again?" and replays (same order, new cards) only
when both say yes. There is no time limit: a player can forfeit instead. The app polls GET /duels/{id}.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.routes.game import (
    ATTACK_CARDS, HAND_SIZE, _attack_view, _card_or_404, _card_view, _saved_portfolio, deal_for_village, notify,
    settle_attack,
)
from app.core.auth import current_user_id
from app.db.models import Attack, Duel, Player
from app.db.session import get_db
from app.schemas.auth import NICKNAME_PATTERN
from app.schemas.game import AttackView, CardView
from app.services.economy import lock_village
from app.stress.bundle import Bundle, get_bundle

router = APIRouter(prefix="/duels", tags=["duels"])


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
    # My cards not yet played this round; empty before accepting and once I have played 3.
    my_cards: list[CardView]
    # This round's attacks (one card each) in the order played: challenger, opponent, challenger, ...
    attacks: list[AttackView]


def _left(cards: list[str] | None) -> int:
    """Cards a player may still play this round: each card played leaves the hand."""
    return 0 if cards is None else len(cards) - (HAND_SIZE - ATTACK_CARDS)


def _turn(duel: Duel) -> str | None:
    if duel.status != "playing":
        return None
    # Even hands: the challenger, who goes first, is due.
    return duel.challenger_id if _left(duel.challenger_cards) == _left(duel.opponent_cards) else duel.opponent_id


def _side(duel: Duel, user_id: str) -> str:
    return "challenger" if user_id == duel.challenger_id else "opponent"


def _other(duel: Duel, user_id: str) -> str:
    return duel.opponent_id if user_id == duel.challenger_id else duel.challenger_id


async def _icons(db: AsyncSession, names: set[str]) -> dict[str, str | None]:
    return dict((await db.execute(select(Player.nickname, Player.icon).where(Player.nickname.in_(names)))).all())


def _summary(duel: Duel, icons: dict[str, str | None]) -> dict:
    return dict(
        id=duel.id,
        challenger=duel.challenger_id,
        challenger_icon=icons.get(duel.challenger_id),
        opponent=duel.opponent_id,
        opponent_icon=icons.get(duel.opponent_id),
        status=duel.status,
        round=duel.round,
        turn=_turn(duel),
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
    if duel.status != "playing" or _left(codes) <= 0:
        codes = []
    return DuelView(
        **_summary(duel, await _icons(db, {duel.challenger_id, duel.opponent_id})),
        challenger_stars=stars[duel.challenger_id],
        opponent_stars=stars[duel.opponent_id],
        winner=duel.winner_id,
        forfeited_by=duel.forfeited_by,
        challenger_rematch=duel.challenger_rematch,
        opponent_rematch=duel.opponent_rematch,
        my_cards=[_card_view(bundle, bundle.card(code)) for code in codes if bundle.card(code) is not None],
        attacks=[_attack_view(attack) for attack in attacks],
    )


async def _my_duel(db: AsyncSession, duel_id: UUID, user_id: str, *, state: str | None = None) -> Duel:
    """The duel, locked so two moves on it run in turn; 404 unless I play in it, 409 unless it is in `state`."""
    duel = await db.get(Duel, duel_id, with_for_update=True)
    if duel is None or user_id not in {duel.challenger_id, duel.opponent_id}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Duel not found")
    if state is not None and duel.status != state:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Duel is {duel.status}, not {state}")
    return duel


async def _has_village(db: AsyncSession, owner_id: str) -> bool:
    portfolio = await _saved_portfolio(db, owner_id)
    return portfolio is not None and bool(portfolio.holdings)


async def _deal(db: AsyncSession, duel: Duel, bundle: Bundle) -> None:
    """Each player's 8 are dealt for the other's village, like a raid hand (app/services/raid_hand.py)."""
    duel.challenger_cards = deal_for_village(bundle, await _saved_portfolio(db, duel.opponent_id))
    duel.opponent_cards = deal_for_village(bundle, await _saved_portfolio(db, duel.challenger_id))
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
    duel = await db.get(Duel, duel_id)
    if duel is None or user_id not in {duel.challenger_id, duel.opponent_id}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Duel not found")
    return await _view(db, bundle, duel, user_id)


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
        charge_fee=len(hand) == HAND_SIZE, duel_id=duel.id, duel_round=duel.round,
    )
    setattr(duel, f"{side}_cards", [code for code in hand if code != card.code])  # a new list, so it is saved

    if _left(duel.opponent_cards) == 0:  # the opponent played last: settle the round
        stars = {duel.challenger_id: 0, duel.opponent_id: 0}
        for attack in await _round_attacks(db, duel):
            stars[attack.attacker_id] += attack.stars
        mine, theirs = stars[duel.challenger_id], stars[duel.opponent_id]
        if mine == theirs:
            duel.status = "tied"
        else:
            duel.status = "done"
            duel.winner_id = duel.challenger_id if mine > theirs else duel.opponent_id
    await db.commit()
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
    return await _view(db, bundle, duel, user_id)
