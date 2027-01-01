"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

_TOKEN_PATTERN = re.compile(r"sbr_[a-z0-9]{12}_[A-Za-z0-9_-]{43}")
_AUTH_SCHEME_PATTERN = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_DSN_PATTERN = re.compile(r"(?i)\b(postgresql|postgres)(?:\+[a-z0-9_]+)?://[^\s\"']+")
_KEY_VALUE_PATTERN = re.compile(
    r"(?i)\b([a-z0-9_]*(?:token|secret|password|passwd|pepper|hmac_key|fingerprint_key|database_url|dsn|authorization|cookie|api_key)[a-z0-9_]*)"
    r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}]+)"
)
_JSON_SECRET_PATTERN = re.compile(
    r"(?i)(\"[a-z0-9_]*(?:token|secret|password|pepper|key|dsn)[a-z0-9_]*\"\s*:\s*)\"[^\"]*\""
)

_SENSITIVE_EXTRAS = ("authorization", "token", "secret", "password", "pepper", "cookie")
_STANDARD_RECORD_KEYS = frozenset(
    logging.LogRecord("", logging.INFO, "", 0, "", (), None).__dict__.keys()
) | {"message", "asctime", "taskName"}


class Redactor:
    """Replaces credentials and registered secret values with [REDACTED]."""

    def __init__(self) -> None:
        self._secrets: list[str] = []

    def register(self, secret: str | None) -> None:
        if secret and len(secret) >= 8 and secret not in self._secrets:
            self._secrets.append(secret)
            self._secrets.sort(key=len, reverse=True)

    def redact(self, text: str) -> str:
        if not text:
            return text
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        text = _DSN_PATTERN.sub("postgresql://[REDACTED]", text)
        text = _AUTH_SCHEME_PATTERN.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
        text = _TOKEN_PATTERN.sub(REDACTED, text)
        text = _JSON_SECRET_PATTERN.sub(lambda m: f'{m.group(1)}"{REDACTED}"', text)
        text = _KEY_VALUE_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
        return text

    def redact_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {key: self.redact_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact_value(item) for item in value]
        return value


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_EXTRAS)


class JsonFormatter(logging.Formatter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self.redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": self.redactor.redact(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD_RECORD_KEYS or key.startswith("_"):
                continue
            payload[key] = REDACTED if _is_sensitive_key(key) else self.redactor.redact_value(value)
        if record.exc_info and record.exc_info[1] is not None:
            payload["error_type"] = type(record.exc_info[1]).__name__
        line = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
        return self.redactor.redact(line)


def configure_logging(level: str = "INFO", redactor: Redactor | None = None, stream: Any = None) -> logging.Logger:
    redactor = redactor or Redactor()
    logger = logging.getLogger("agent_bridge")
    logger.setLevel(level)
    logger.propagate = False
    logger.handlers.clear()
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(redactor))
    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"agent_bridge.{name}")
