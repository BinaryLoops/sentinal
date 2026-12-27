from datetime import datetime, timedelta, timezone
from functools import lru_cache
import uuid

import bcrypt
import jwt

from app.core.config import get_settings

BCRYPT_MAX_BYTES = 72


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    # Generated once so unknown-account logins perform the same bcrypt work as real ones.
    return bcrypt.hashpw(b"sentinel-dummy-password", bcrypt.gensalt()).decode("utf-8")


def hash_password(password: str) -> str:
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        raise ValueError("Password must be at most 72 bytes")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def verify_password_dummy(password: str) -> None:
    """Burn comparable CPU time when a login targets an unknown account."""
    verify_password(password, _dummy_hash())


def create_access_token(
    subject: str,
    *,
    session_id: str | None = None,
    organization_id: str | None = None,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    settings = get_settings()
    expires_in = int(
        (expires_delta or timedelta(minutes=settings.access_token_expire_minutes)).total_seconds()
    )
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "sid": session_id or "",
        "org": organization_id or "",
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        "type": "access",
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    return jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "exp", "iat"]},
    )
