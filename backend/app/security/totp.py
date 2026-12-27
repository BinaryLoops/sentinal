"""RFC 6238 time-based one-time passwords (TOTP) implemented with the standard library."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import time
from urllib.parse import quote

DIGITS = 6
SECRET_BYTES = 20


def generate_secret() -> str:
    return base64.b32encode(os.urandom(SECRET_BYTES)).decode("ascii").rstrip("=")


def _normalise(secret: str) -> bytes:
    padded = secret.upper() + "=" * (-len(secret) % 8)
    return base64.b32decode(padded, casefold=True)


def totp_code(secret: str, *, for_time: float | None = None, step: int = 30) -> str:
    counter = int((time.time() if for_time is None else for_time) // step)
    digest = hmac.new(_normalise(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10**DIGITS)).zfill(DIGITS)


def verify_totp(secret: str, code: str, *, for_time: float | None = None, step: int = 30, window: int = 1) -> bool:
    candidate = (code or "").strip().replace(" ", "")
    if len(candidate) != DIGITS or not candidate.isdigit():
        return False
    now = time.time() if for_time is None else for_time
    matched = False
    for offset in range(-window, window + 1):
        expected = totp_code(secret, for_time=now + offset * step, step=step)
        if hmac.compare_digest(candidate, expected):
            matched = True
    return matched


def provisioning_uri(secret: str, account: str, issuer: str = "SENTINEL") -> str:
    label = quote(f"{issuer}:{account}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period=30"
