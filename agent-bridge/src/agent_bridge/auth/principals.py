"""Resolve an Authorization header to an authenticated Principal."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import Credential, Principal as PrincipalRow
from . import tokens
from .policy import CHANNEL_BY_ROLE, CREDENTIAL_TYPE_BY_ROLE, REQUIRED_SCOPE_BY_SURFACE, role_allowed_on_surface

BEARER = "bearer"


@dataclass(frozen=True)
class Principal:
    id: uuid.UUID
    principal_key: str
    role: str
    display_name: str
    channel: str | None
    credential_id: uuid.UUID
    credential_type: str
    auth_method: str


class AuthFailure(Exception):
    """Authentication failed; `reason` is for the audit log, never the response body."""

    def __init__(self, reason: str, code: str = "unauthenticated", principal_id: uuid.UUID | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.principal_id = principal_id


def parse_authorization(headers: list[str]) -> str | None:
    """Return the bearer token from exactly one well-formed Authorization header."""
    if len(headers) != 1:
        return None
    value = headers[0].strip()
    parts = value.split(" ")
    if len(parts) != 2 or parts[0].lower() != BEARER or not parts[1]:
        return None
    if any(ch.isspace() for ch in parts[1]):
        return None
    return parts[1]


def _expected_issuer(settings: Settings) -> str | None:
    if not settings.public_base_url:
        return None
    return settings.public_base_url.rstrip("/")


def _check_oauth(
    credential: Credential, principal: PrincipalRow, settings: Settings, surface: str, now: datetime
) -> None:
    if principal.role != "coordinator":
        raise AuthFailure("role_credential_mismatch", principal_id=principal.id)
    if credential.expires_at is None or credential.expires_at <= now:
        raise AuthFailure("credential_expired", principal_id=principal.id)
    issuer = _expected_issuer(settings)
    if issuer is None or credential.issuer != issuer:
        raise AuthFailure("oauth_issuer_mismatch", principal_id=principal.id)
    if credential.audience != f"{issuer}/mcp":
        raise AuthFailure("oauth_audience_mismatch", principal_id=principal.id)
    required_scope = REQUIRED_SCOPE_BY_SURFACE.get(surface)
    if required_scope is None or required_scope not in (credential.scopes or []):
        raise AuthFailure("oauth_scope_missing", principal_id=principal.id)


def resolve_bearer(session: Session, *, settings: Settings, token: str, surface: str) -> Principal:
    """Authenticate a bearer token for a surface. Writes last_used_at on success."""
    pepper = settings.token_pepper.get_secret_value() if settings.token_pepper else ""
    parsed = tokens.parse_token(token)
    if parsed is None:
        raise AuthFailure("malformed_token")

    credential = session.query(Credential).filter(Credential.key_id == parsed.key_id).one_or_none()
    if credential is None:
        tokens.burn_comparison(pepper)
        raise AuthFailure("unknown_key_id")
    if not tokens.verify_secret(pepper, parsed.secret, credential.token_hash):
        raise AuthFailure("invalid_secret")

    now = datetime.now(timezone.utc)
    if credential.revoked_at is not None and credential.revoked_at <= now:
        raise AuthFailure("credential_revoked", principal_id=credential.principal_id)
    if credential.expires_at is not None and credential.expires_at <= now:
        raise AuthFailure("credential_expired", principal_id=credential.principal_id)

    principal = session.get(PrincipalRow, credential.principal_id)
    if principal is None or principal.disabled_at is not None:
        raise AuthFailure("principal_disabled", principal_id=credential.principal_id)

    expected_type = CREDENTIAL_TYPE_BY_ROLE.get(principal.role)
    if expected_type is None or credential.credential_type != expected_type:
        raise AuthFailure("role_credential_mismatch", principal_id=principal.id)

    if credential.credential_type == "oauth_access":
        _check_oauth(credential, principal, settings, surface, now)

    if not role_allowed_on_surface(principal.role, surface):
        raise AuthFailure("wrong_surface", code="forbidden", principal_id=principal.id)

    session.execute(
        update(Credential).where(Credential.id == credential.id).values(last_used_at=now)
    )

    if credential.credential_type == "oauth_access":
        auth_method = "oauth_access"
    else:
        auth_method = "bearer"
    return Principal(
        id=principal.id,
        principal_key=principal.principal_key,
        role=principal.role,
        display_name=principal.display_name,
        channel=CHANNEL_BY_ROLE.get(principal.role),
        credential_id=credential.id,
        credential_type=credential.credential_type,
        auth_method=auth_method,
    )
