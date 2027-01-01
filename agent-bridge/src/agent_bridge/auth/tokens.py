"""Bearer credential format and HMAC-SHA-256 hashing at rest.

An agent credential is ``sbr_<key_id>_<secret>``: ``key_id`` is a 12-character
lowercase alphanumeric lookup handle and ``secret`` is 32 random bytes encoded
as unpadded base64url (43 characters). Only HMAC-SHA-256(pepper, secret) is
stored, never the secret or the full token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

KEY_ID_RE = re.compile(r"^[a-z0-9]{12}$")
SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
TOKEN_RE = re.compile(r"^sbr_([a-z0-9]{12})_([A-Za-z0-9_-]{43})$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_KEY_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_DUMMY_DIGEST = "0" * 64


@dataclass(frozen=True)
class ParsedToken:
    key_id: str
    secret: str


def token_digest(pepper: str, secret: str) -> str:
    return hmac.new(pepper.encode("utf-8"), secret.encode("ascii"), hashlib.sha256).hexdigest()


def parse_token(token: str) -> ParsedToken | None:
    if not isinstance(token, str):
        return None
    match = TOKEN_RE.fullmatch(token)
    if match is None:
        return None
    return ParsedToken(key_id=match.group(1), secret=match.group(2))


def verify_secret(pepper: str, secret: str, stored_digest: str) -> bool:
    expected = token_digest(pepper, secret)
    return hmac.compare_digest(expected, stored_digest)


def burn_comparison(pepper: str) -> None:
    """Spend the same hashing work when the key id is unknown, to avoid a timing oracle."""
    hmac.compare_digest(token_digest(pepper, "A" * 43), _DUMMY_DIGEST)


def generate_credential() -> tuple[str, str, str]:
    """Return (key_id, secret, full token). The token is shown once, never stored."""
    key_id = "".join(secrets.choice(_KEY_ID_ALPHABET) for _ in range(12))
    secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    return key_id, secret, f"sbr_{key_id}_{secret}"
