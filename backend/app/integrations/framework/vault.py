"""Encrypted storage of integration secrets; plaintext never leaves this module for responses."""

from __future__ import annotations

import json

from app.core.field_crypto import decrypt_value, encrypt_value

MASK = "********"


def encrypt_secrets(secrets: dict[str, str]) -> str:
    if not secrets:
        return ""
    payload = {key: encrypt_value(str(value)) for key, value in secrets.items() if value not in (None, "")}
    if not payload:
        return ""
    return json.dumps(payload, sort_keys=True)


def decrypt_secrets(blob: str) -> dict[str, str]:
    if not blob:
        return {}
    try:
        raw = json.loads(blob)
    except ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, token in raw.items():
        try:
            out[str(key)] = decrypt_value(str(token))
        except ValueError:
            continue
    return out


def secret_hints(blob: str, fields: list[str]) -> dict[str, dict]:
    """Describe stored secrets without revealing them: only whether a value is set."""
    stored = decrypt_secrets(blob)
    return {key: {"configured": bool(stored.get(key))} for key in fields}
