"""Redaction and size limits for stored webhook payloads and notification content."""

from __future__ import annotations

import re
from typing import Any

SECRET_KEY_PATTERN = re.compile(
    r"(token|secret|password|passwd|authorization|api[_-]?key|credential|cookie|private[_-]?key|session)",
    re.IGNORECASE,
)
BEARER_PATTERN = re.compile(r"\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
URL_CREDENTIAL_PATTERN = re.compile(r"(https?://)([^/@\s:]+):([^/@\s]+)@")
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_STRING = 2000
MAX_ITEMS = 100


def redact(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS:
                out["_truncated"] = True
                break
            text_key = str(key)
            if SECRET_KEY_PATTERN.search(text_key):
                out[text_key] = "[redacted]"
            else:
                out[text_key] = redact(item, depth=depth + 1)
        return out
    if isinstance(value, list):
        if len(value) > MAX_ITEMS:
            return [redact(item, depth=depth + 1) for item in value[:MAX_ITEMS]] + ["[truncated]"]
        return [redact(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        cleaned = BEARER_PATTERN.sub(r"\1 [redacted]", value)
        cleaned = URL_CREDENTIAL_PATTERN.sub(r"\1[redacted]@", cleaned)
        return cleaned[:MAX_STRING]
    return value


def sanitize_text(text: str, limit: int = 2000) -> str:
    cleaned = BEARER_PATTERN.sub(r"\1 [redacted]", text or "")
    cleaned = URL_CREDENTIAL_PATTERN.sub(r"\1[redacted]@", cleaned)
    return cleaned[:limit]


def redact_secret_values(text: str, secret_values: list[str]) -> str:
    """Replace any literal stored secret that may have leaked into external content."""
    cleaned = text
    for value in secret_values:
        if value and len(value) >= 6 and value in cleaned:
            cleaned = cleaned.replace(value, "[redacted]")
    return cleaned
