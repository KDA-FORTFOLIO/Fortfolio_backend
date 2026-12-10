import hashlib
import hmac
import secrets
import time

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import Player
from app.db.session import get_db

bearer = HTTPBearer(auto_error=False)
PIN_ITERATIONS = 100_000

# Token hash -> (nickname, expiry), so a request skips a database round trip. Only valid tokens go in,
# at most one per player; POST /auth/enter drops the replaced one.
# shortcut: one process only (the Dockerfile runs one uvicorn); with several workers a replaced token
# keeps working on the others for up to TOKEN_CACHE_SECONDS, so move this to a shared store then.
TOKEN_CACHE_SECONDS = 60
_token_cache: dict[str, tuple[str, float]] = {}


def forget_tokens(nickname: str) -> None:
    for key in [key for key, (name, _) in _token_cache.items() if name == nickname]:
        del _token_cache[key]


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, PIN_ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def pin_matches(pin: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    candidate = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), PIN_ITERATIONS)
    return hmac.compare_digest(candidate.hex(), digest)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def user_for_token(db: AsyncSession, token: str) -> str | None:
    """The player a token from POST /auth/enter belongs to; None if it is unknown or was replaced."""
    token_hash = hash_token(token)
    cached = _token_cache.get(token_hash)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    nickname = await db.scalar(select(Player.nickname).where(Player.token_hash == token_hash))
    if nickname:
        _token_cache[token_hash] = (nickname, time.monotonic() + TOKEN_CACHE_SECONDS)
    return nickname


async def current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    x_debug_user_id: str | None = Header(default=None, max_length=128),
    db: AsyncSession = Depends(get_db),
) -> str:
    """Identify the player by the token from POST /auth/enter.

    In local and development (the shared test server) X-Debug-User-ID also stands
    in for a user, so developers skip signing in. It is rejected in production.
    """
    user_id = getattr(request.state, "user_id", None)
    if user_id:
        return str(user_id)
    if credentials:
        nickname = await user_for_token(db, credentials.credentials)
        if nickname:
            return nickname
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token is invalid or was replaced by a newer sign-in")
    if settings.debug_identity_enabled and x_debug_user_id:
        return x_debug_user_id
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated user context is not available",
    )
