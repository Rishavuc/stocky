"""Session tokens: signed JWTs, and the FastAPI dependencies that read them.

Every login path (password, register, Google) calls issue_session_token.
Every protected route depends on current_user_id. Nothing else should
parse tokens.
"""
import time
from typing import Optional

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import is_jwt_secret_supplied, settings
from app.database import get_db
from app.models.entities import User

# Only HMAC algorithms: a signed token must need our secret. Pinning the list
# also blocks the classic "alg: none" forgery.
_ALLOWED_ALGORITHMS = {"HS256", "HS384", "HS512"}

# Secrets that have shipped in this repo; never acceptable in production.
_KNOWN_DEFAULT_SECRETS = {
    "investors_eye_super_secret_jwt_key_2026",
    "dev_secret_key_change_in_production_investors_eye_2026",
}


def check_jwt_config() -> None:
    """Called at startup. Refuses to run production with a weak secret."""
    if settings.JWT_ALGORITHM not in _ALLOWED_ALGORITHMS:
        raise RuntimeError(f"JWT_ALGORITHM must be one of {sorted(_ALLOWED_ALGORITHMS)}")
    secret = settings.JWT_SECRET_KEY or ""
    weak = (
        secret in _KNOWN_DEFAULT_SECRETS
        or len(secret) < 32
        or (settings.APP_ENV.lower() == "production" and not is_jwt_secret_supplied())
    )
    if weak and settings.APP_ENV.lower() == "production":
        raise RuntimeError(
            "JWT_SECRET_KEY must be an explicitly configured random value of 32+ characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    if weak:
        print("WARNING: JWT_SECRET_KEY is a default/weak value. Fine for local dev, never for launch.")


def check_database_config() -> None:
    """Production must use a persistent managed database unless explicitly overridden."""
    if settings.APP_ENV.lower() != "production":
        return
    url = settings.DATABASE_URL.lower()
    if url.startswith("sqlite") and not settings.ALLOW_SQLITE_PRODUCTION:
        raise RuntimeError(
            "Production is configured with SQLite. Set DATABASE_URL to the Render PostgreSQL "
            "connection string (postgresql+asyncpg://...), or set ALLOW_SQLITE_PRODUCTION=true "
            "only for a deliberate temporary migration test."
        )
    if url.startswith("postgres") and "asyncpg" not in url:
        raise RuntimeError("DATABASE_URL must use the postgresql+asyncpg:// scheme for async SQLAlchemy.")


def issue_session_token(user_id: str) -> str:
    now = int(time.time())
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "typ": "session",
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_session_token(token: str) -> Optional[str]:
    """Returns the user id if the token is ours, unexpired and untampered."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "session":
        return None
    return payload.get("sub")


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


async def optional_user_id(authorization: Optional[str] = Header(None)) -> Optional[str]:
    token = _bearer(authorization)
    return decode_session_token(token) if token else None


async def current_user_id(
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
) -> str:
    """Validate the JWT and confirm the account still exists."""
    token = _bearer(authorization)
    user_id = decode_session_token(token) if token else None
    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Please sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    result = await db.execute(select(User.user_id).where(User.user_id == user_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=401,
            detail="Session is no longer valid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id


async def require_admin(user_id: str = Depends(current_user_id)) -> str:
    """Admin-only dependency for sensitive operations such as Kite token updates."""
    allowed_ids = {
        part.strip()
        for part in (settings.ADMIN_USER_IDS or "").split(",")
        if part.strip()
    }
    if not allowed_ids or user_id not in allowed_ids:
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user_id
