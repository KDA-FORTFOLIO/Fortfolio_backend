from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.models import PushSubscription
from app.db.session import get_db
from app.schemas.push import PushKeyView, PushStateView, PushSubscriptionInput
from app.services import push

router = APIRouter(prefix="/push", tags=["push"])


@router.get("/key", response_model=PushKeyView)
async def push_key() -> PushKeyView:
    """The applicationServerKey for pushManager.subscribe()."""
    key = push.public_key()
    if key is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Push notifications are not configured on this server")
    return PushKeyView(public_key=key)


@router.put("/subscription", response_model=PushStateView)
async def save_subscription(
    payload: PushSubscriptionInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
) -> PushStateView:
    """Send my notifications to this device. Call it after every sign-in and app start; repeating is harmless."""
    # Drops my old device, and this device's previous player: it notifies only who is signed in on it now.
    await db.execute(
        delete(PushSubscription).where(
            or_(PushSubscription.owner_id == user_id, PushSubscription.endpoint == payload.endpoint)
        )
    )
    db.add(PushSubscription(owner_id=user_id, endpoint=payload.endpoint, p256dh=payload.keys.p256dh, auth=payload.keys.auth))
    await db.commit()
    return PushStateView(subscribed=True)


@router.delete("/subscription", response_model=PushStateView)
async def delete_subscription(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)) -> PushStateView:
    """Stop my notifications. Call it before signing out (signing out only drops the token in the app)."""
    await db.execute(delete(PushSubscription).where(PushSubscription.owner_id == user_id))
    await db.commit()
    return PushStateView(subscribed=False)
