"""Webhook signature verification and outbound request signing."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone

from app.integrations.framework.errors import WebhookSignatureError

SIGNATURE_PREFIX = "sha256="


def _hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def signed_payload(timestamp: str, body: bytes) -> bytes:
    return timestamp.encode("ascii") + b"." + body


def compute_signature(secret: str, timestamp: str, body: bytes) -> str:
    return SIGNATURE_PREFIX + _hmac_hex(secret, signed_payload(timestamp, body))


def verify_generic_signature(
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    *,
    now: datetime | None = None,
    skew_seconds: int = 300,
) -> datetime:
    """Verify ``X-Sentinel-Signature`` over ``timestamp.body`` and enforce a replay window.

    Returns the parsed request timestamp. Raises WebhookSignatureError with a stable reason.
    """
    if not secret:
        raise WebhookSignatureError("Webhook signing secret is not configured", reason="not_configured")
    if not timestamp:
        raise WebhookSignatureError("Missing signature timestamp", reason="missing_timestamp")
    if not signature:
        raise WebhookSignatureError("Missing signature", reason="missing_signature")
    try:
        sent_at = datetime.fromtimestamp(float(timestamp), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise WebhookSignatureError("Malformed signature timestamp", reason="malformed_timestamp") from None
    current = now or datetime.now(timezone.utc)
    if abs((current - sent_at).total_seconds()) > skew_seconds:
        raise WebhookSignatureError("Signature timestamp is outside the allowed window", reason="timestamp_outside_window")
    expected = compute_signature(secret, timestamp, body)
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookSignatureError("Signature does not match", reason="invalid_signature")
    return sent_at


def verify_github_signature(secret: str, signature: str | None, body: bytes) -> None:
    if not secret:
        raise WebhookSignatureError("Webhook signing secret is not configured", reason="not_configured")
    if not signature:
        raise WebhookSignatureError("Missing signature", reason="missing_signature")
    expected = SIGNATURE_PREFIX + _hmac_hex(secret, body)
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookSignatureError("Signature does not match", reason="invalid_signature")


def verify_shared_token(secret: str, supplied: str | None) -> None:
    if not secret:
        raise WebhookSignatureError("Webhook signing secret is not configured", reason="not_configured")
    if not supplied:
        raise WebhookSignatureError("Missing webhook token", reason="missing_signature")
    if not hmac.compare_digest(secret.encode("utf-8"), supplied.encode("utf-8")):
        raise WebhookSignatureError("Webhook token does not match", reason="invalid_signature")
