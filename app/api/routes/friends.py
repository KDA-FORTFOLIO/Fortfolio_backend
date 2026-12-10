"""Friends: request by nickname, the other player accepts. Friends only get a shortcut list;
any village can still be visited and attacked."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.game import notify
from app.core.auth import current_user_id
from app.db.models import Friendship, Player, Portfolio, PortfolioHolding
from app.db.models.game import utc_now
from app.db.session import get_db
from app.schemas.auth import FriendRequestInput, FriendStatusView, FriendsView, FriendView

router = APIRouter(prefix="/friends", tags=["friends"])


def _accepted(me: str) -> dict:
    """Push to the player whose request was just accepted."""
    return {"title": "친구 요청을 수락했어요", "body": f"{me}님과 친구가 됐어요", "friend": me}


def _pair(one: str, other: str) -> tuple[str, str]:
    return (one, other) if one < other else (other, one)


async def _row(db: AsyncSession, me: str, other: str) -> Friendship | None:
    return await db.get(Friendship, _pair(me, other), with_for_update=True)


@router.get("", response_model=FriendsView)
async def list_friends(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Friends and pending requests, each with the player's icon and building count."""
    rows = list(
        await db.scalars(select(Friendship).where(or_(Friendship.player_a == user_id, Friendship.player_b == user_id)))
    )
    others = [row.player_b if row.player_a == user_id else row.player_a for row in rows]
    icons = dict((await db.execute(select(Player.nickname, Player.icon).where(Player.nickname.in_(others)))).all())
    buildings = dict(
        (
            await db.execute(
                select(Portfolio.owner_id, func.count(PortfolioHolding.id))
                .join(PortfolioHolding)
                .where(Portfolio.owner_id.in_(others))
                .group_by(Portfolio.owner_id)
            )
        ).all()
    )
    view = FriendsView(friends=[], incoming=[], outgoing=[])
    for row, other in sorted(zip(rows, others), key=lambda pair: pair[1]):
        group = view.friends if row.accepted_at else view.outgoing if row.requester_id == user_id else view.incoming
        group.append(FriendView(nickname=other, icon=icons.get(other), buildings=buildings.get(other, 0)))
    return view


@router.post("", response_model=FriendStatusView)
async def request_friend(
    payload: FriendRequestInput,
    background: BackgroundTasks,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Send a request. If that player already asked me, we become friends at once."""
    other = payload.nickname
    if other == user_id:
        raise HTTPException(422, "You cannot befriend yourself")
    if await db.get(Player, other) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Player not found")
    row = await _row(db, user_id, other)
    if row is not None:
        if row.accepted_at or row.requester_id == user_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "Already friends or already requested")
        row.accepted_at = utc_now()
        await db.commit()
        await notify(db, background, other, _accepted(user_id))
        return FriendStatusView(status="friends")
    player_a, player_b = _pair(user_id, other)
    db.add(Friendship(player_a=player_a, player_b=player_b, requester_id=user_id))
    try:
        await db.commit()
    except IntegrityError:  # both asked at the same moment; the app reloads the list
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Already friends or already requested")
    await notify(
        db, background, other, {"title": "친구 요청이 왔어요", "body": f"{user_id}님이 친구를 신청했어요", "friend": user_id}
    )
    return FriendStatusView(status="requested")


@router.post("/{nickname}/accept", response_model=FriendStatusView)
async def accept_friend(
    nickname: str,
    background: BackgroundTasks,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    row = await _row(db, user_id, nickname)
    if row is None or row.accepted_at or row.requester_id != nickname:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No request from this player")
    row.accepted_at = utc_now()
    await db.commit()
    await notify(db, background, nickname, _accepted(user_id))
    return FriendStatusView(status="friends")


@router.delete("/{nickname}", response_model=FriendStatusView)
async def remove_friend(
    nickname: str,
    pending: bool = Query(default=False, description="Only refuse or cancel a request; 409 if already friends"),
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Unfriend, refuse a request sent to me, or cancel one I sent."""
    row = await _row(db, user_id, nickname)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No friend or request with this player")
    if pending and row.accepted_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already friends")
    await db.delete(row)
    await db.commit()
    return FriendStatusView(status="removed")
