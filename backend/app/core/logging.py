"""Log redaction: removes credentials and secrets from log records before they are emitted."""

from __future__ import annotations

import logging
import re

SECRET_PATTERNS = [
    (re.compile(r"(?i)\b(password|passwd|pwd|new_password|current_password|secret|token|access_token|refresh_token|api[_-]?key|totp_code|mfa_secret)\b(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\bauthorization\b(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|bearer\s+[^\s,;&}\]]+|basic\s+[^\s,;&}\]]+|[^\s,;&}\]]+)"), r"authorization\1[REDACTED]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "[REDACTED_JWT]"),
    (re.compile(r"\b(otpauth://[^\s]+)"), "[REDACTED_OTP_URI]"),
]


def redact_text(text: str) -> str:
    result = text
    for pattern, replacement in SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class SecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        redacted = redact_text(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def install_log_redaction() -> None:
    root = logging.getLogger()
    for handler in root.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(SecretRedactingFilter())
    logging.getLogger("uvicorn.access").addFilter(SecretRedactingFilter())
