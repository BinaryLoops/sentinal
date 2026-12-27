"""Secret handling helpers: key derivation and constant-time comparison."""

from __future__ import annotations

import hashlib
import hmac

from app.core.config import get_settings


def derive_purpose_key(label: str) -> bytes:
    """Derive an application-specific 32-byte key from the configured master secret."""
    settings = get_settings()
    master = settings.jwt_secret.encode("utf-8")
    return hmac.new(master, f"sentinel-m8:{label}".encode("utf-8"), hashlib.sha256).digest()


def audit_hmac_key() -> bytes:
    override = (get_settings().audit_hmac_key or "").strip()
    if override:
        return override.encode("utf-8")
    return derive_purpose_key("security-audit-hmac")


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
