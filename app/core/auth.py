from fastapi import Header, HTTPException, Request, status

from app.core.config import settings


async def current_user_id(
    request: Request,
    x_debug_user_id: str | None = Header(default=None, max_length=128),
) -> str:
    """Read identity from the future in-app auth middleware.

    In local and development (the shared test server) X-Debug-User-ID stands
    in for a user. It is not authentication and is rejected in production.
    """
    user_id = getattr(request.state, "user_id", None)
    if user_id:
        return str(user_id)
    if settings.debug_identity_enabled and x_debug_user_id:
        return x_debug_user_id
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated user context is not available",
    )
