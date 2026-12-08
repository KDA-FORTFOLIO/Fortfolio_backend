import asyncio
import secrets
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id, forget_tokens, hash_pin, hash_token, pin_matches
from app.db.models import Player, PushSubscription
from app.db.models.game import utc_now
from app.db.session import get_db
from app.schemas.auth import EnterInput, EnterView, MeView, ProfileInput
from app.schemas.game import TIER_ORDER

router = APIRouter(prefix="/auth", tags=["auth"])
profile_router = APIRouter(tags=["profile"])

# A 4-digit PIN has 10,000 values, so wrong guesses must be slowed down.
MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)
# PIN hashes run two at a time. More threads only split the same CPU and starve the event loop,
# so connections already checked out are not handed back and the pool times out.
PIN_WORK = asyncio.Semaphore(2)


async def pin_work(func, *args):
    async with PIN_WORK:
        return await run_in_threadpool(func, *args)


@router.post("/enter", response_model=EnterView)
async def enter(payload: EnterInput, db: AsyncSession = Depends(get_db)) -> EnterView:
    """Register a new nickname with its PIN, or sign in to an existing one."""
    now = utc_now()
    player = await db.get(Player, payload.nickname)
    # Hand the connection back while the PIN hash runs (CPU-bound, ~1 s on a small server), so a burst
    # of sign-ins cannot empty the pool. The player stays loaded (expire_on_commit=False).
    await db.commit()
    created = player is None
    if created:
        player = Player(nickname=payload.nickname, pin_hash=await pin_work(hash_pin, payload.pin), failed_attempts=0)
        db.add(player)
    else:
        locked_until = player.locked_until
        if locked_until and locked_until.tzinfo is None:  # SQLite drops the time zone
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        if locked_until and locked_until > now:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong PINs; try again later")
        if not await pin_work(pin_matches, payload.pin, player.pin_hash):
            player.failed_attempts += 1
            if player.failed_attempts >= MAX_FAILED_ATTEMPTS:
                player.failed_attempts = 0
                player.locked_until = now + LOCK_DURATION
            await db.commit()
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong PIN for this nickname")
        player.failed_attempts = 0
        player.locked_until = None

    token = secrets.token_urlsafe(32)
    player.token_hash = hash_token(token)
    try:
        # This sign-in signs the previous device out, so stop notifying it; the app subscribes again.
        await db.execute(delete(PushSubscription).where(PushSubscription.owner_id == player.nickname))
        await db.commit()
    except IntegrityError:  # someone registered the same nickname a moment earlier
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Nickname was just taken; try again")
    forget_tokens(player.nickname)  # the previous device's token stops working right away
    return EnterView(nickname=player.nickname, icon=player.icon, token=token, created=created)


@router.get("/me", response_model=MeView)
async def me(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)) -> MeView:
    player = await db.get(Player, user_id)  # None for a debug id
    return MeView(nickname=user_id, icon=player.icon if player else None)


@profile_router.put("/profile/me", response_model=MeView)
async def update_profile(
    payload: ProfileInput, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)
) -> MeView:
    """Change my profile picture (shown on my name tag, in friend lists and in attack records)."""
    player = await db.get(Player, user_id)
    if player is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Player not found")
    if payload.icon.startswith("tier_"):
        tier = payload.icon.removeprefix("tier_")
        if tier not in TIER_ORDER:
            raise HTTPException(status_code=422, detail="Unknown tier icon")
        if TIER_ORDER.index(tier) > player.best_tier_rank:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Tier icon is locked")
    player.icon = payload.icon
    await db.commit()
    return MeView(nickname=user_id, icon=player.icon)
