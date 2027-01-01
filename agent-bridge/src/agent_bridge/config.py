"""Bridge configuration (BRIDGE_* environment variables).

Validation is fail closed. Errors name the offending variable and never echo
its value, so a DSN password or key never reaches logs or an error page.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

MIN_SECRET_LENGTH = 32
VERSION_LABEL = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
PLACEHOLDER_MARKERS = (
    "changeme",
    "change-me",
    "change_me",
    "placeholder",
    "replace-me",
    "replace_me",
    "your-secret",
    "your_secret",
    "todo",
    "example",
    "<",
    ">",
    "***",
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}


class ConfigurationError(RuntimeError):
    """Raised when the bridge configuration is missing or unsafe."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BRIDGE_", case_sensitive=False, extra="ignore")

    env: Literal["development", "test", "staging", "production"] = "development"

    database_url: SecretStr | None = None

    token_pepper: SecretStr | None = None
    audit_hmac_key: SecretStr | None = None
    audit_hmac_key_version: str = "1"
    audit_hmac_previous_keys: str = ""
    approval_fingerprint_key: SecretStr | None = None
    approval_fingerprint_key_version: str = "1"
    approval_fingerprint_previous_keys: str = ""

    public_base_url: str | None = None

    oauth_client_id: str | None = None
    oauth_client_secret_hash: str | None = None
    oauth_redirect_uris: str | None = None
    oauth_access_token_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    oauth_refresh_token_ttl_days: int = Field(default=30, ge=1, le=366)
    oauth_pairing_max_attempts: int = Field(default=5, ge=1, le=100)
    oauth_pairing_rate_limit_per_15_min: int = Field(default=10, ge=1, le=10000)
    oauth_authorize_rate_limit_per_minute: int = Field(default=60, ge=1, le=100000)

    approval_default_ttl_hours: int = Field(default=24, ge=1, le=720)
    approval_max_ttl_hours: int = Field(default=168, ge=1, le=8760)
    agent_offline_after_seconds: int = Field(default=300, ge=10, le=86400)
    idempotency_retention_hours: int = Field(default=168, ge=1, le=8760)
    audit_retention_days: int = Field(default=365, ge=1, le=3650)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=100000)
    max_tool_argument_bytes: int = Field(default=32768, ge=256, le=1048576)

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def audit_keys(self) -> dict[str, str]:
        keys = _parse_previous_keys(self.audit_hmac_previous_keys, "audit_hmac_previous_keys")
        keys[self.audit_hmac_key_version] = _require_secret(self.audit_hmac_key, "audit_hmac_key")
        return keys

    def approval_fingerprint_keys(self) -> dict[str, str]:
        keys = _parse_previous_keys(self.approval_fingerprint_previous_keys, "approval_fingerprint_previous_keys")
        keys[self.approval_fingerprint_key_version] = _require_secret(self.approval_fingerprint_key, "approval_fingerprint_key")
        return keys


def _require_secret(value: SecretStr | None, field: str) -> str:
    if value is None or not value.get_secret_value():
        raise ConfigurationError(f"Invalid bridge configuration: BRIDGE_{field.upper()} is required.")
    return value.get_secret_value()


def _parse_previous_keys(raw: str, field: str) -> dict[str, str]:
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"Invalid bridge configuration: BRIDGE_{field.upper()} must be a JSON object of version to key."
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigurationError(
            f"Invalid bridge configuration: BRIDGE_{field.upper()} must be a JSON object of version to key."
        )
    result: dict[str, str] = {}
    for version, key in parsed.items():
        if not isinstance(version, str) or not VERSION_LABEL.match(version):
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{field.upper()} contains an invalid key version label."
            )
        if not isinstance(key, str) or len(key) < MIN_SECRET_LENGTH:
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{field.upper()} keys must be at least {MIN_SECRET_LENGTH} characters."
            )
        result[version] = key
    return result


def _has_placeholder(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return True
    return len(set(value)) < 4


def _validate_database_url(settings: Settings) -> None:
    raw = settings.database_url.get_secret_value() if settings.database_url else ""
    if not raw:
        raise ConfigurationError("Invalid bridge configuration: BRIDGE_DATABASE_URL is required.")
    try:
        url = make_url(raw)
    except ArgumentError as exc:
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_DATABASE_URL is not a valid database URL."
        ) from exc
    if url.get_backend_name() != "postgresql" or url.get_driver_name() != "psycopg":
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_DATABASE_URL must use the postgresql+psycopg driver."
        )
    if not url.database:
        raise ConfigurationError("Invalid bridge configuration: BRIDGE_DATABASE_URL must name a database.")
    if settings.is_production:
        if (url.host or "").lower() in LOCAL_HOSTS:
            raise ConfigurationError(
                "Invalid bridge configuration: BRIDGE_DATABASE_URL must not point at a local or socket database in production."
            )
        if _has_placeholder(raw):
            raise ConfigurationError(
                "Invalid bridge configuration: BRIDGE_DATABASE_URL contains a placeholder value in production."
            )


def _validate_secrets(settings: Settings) -> None:
    values: dict[str, str] = {}
    for field in ("token_pepper", "audit_hmac_key", "approval_fingerprint_key"):
        value = _require_secret(getattr(settings, field), field)
        if len(value) < MIN_SECRET_LENGTH:
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{field.upper()} must be at least {MIN_SECRET_LENGTH} characters."
            )
        if settings.is_production and _has_placeholder(value):
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{field.upper()} contains a placeholder value in production."
            )
        values[field] = value
    if len(set(values.values())) != len(values):
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_TOKEN_PEPPER, BRIDGE_AUDIT_HMAC_KEY and "
            "BRIDGE_APPROVAL_FINGERPRINT_KEY must be different values."
        )

    for (version_field, previous_field, key_field) in (
        ("audit_hmac_key_version", "audit_hmac_previous_keys", "audit_hmac_key"),
        ("approval_fingerprint_key_version", "approval_fingerprint_previous_keys", "approval_fingerprint_key"),
    ):
        version = getattr(settings, version_field)
        if not VERSION_LABEL.match(version):
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{version_field.upper()} must match ^[A-Za-z0-9._-]{{1,32}}$."
            )
        previous = _parse_previous_keys(getattr(settings, previous_field), previous_field)
        if version in previous:
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{previous_field.upper()} must not repeat the active version."
            )
        keys = list(previous.values()) + [values[key_field]]
        if len(set(keys)) != len(keys):
            raise ConfigurationError(
                f"Invalid bridge configuration: BRIDGE_{previous_field.upper()} repeats a key value."
            )


def _validate_public_base_url(settings: Settings) -> None:
    if not settings.public_base_url:
        if settings.is_production:
            raise ConfigurationError("Invalid bridge configuration: BRIDGE_PUBLIC_BASE_URL is required in production.")
        return
    parts = urlsplit(settings.public_base_url)
    if parts.scheme != "https" or not parts.hostname:
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_PUBLIC_BASE_URL must be an https:// origin."
        )
    if settings.is_production and parts.hostname.lower() in LOCAL_HOSTS:
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_PUBLIC_BASE_URL must not be a local address in production."
        )
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_PUBLIC_BASE_URL must be a bare https:// origin."
        )


def _validate_lifetimes(settings: Settings) -> None:
    if settings.approval_default_ttl_hours > settings.approval_max_ttl_hours:
        raise ConfigurationError(
            "Invalid bridge configuration: BRIDGE_APPROVAL_DEFAULT_TTL_HOURS must not exceed BRIDGE_APPROVAL_MAX_TTL_HOURS."
        )


def validate_settings(settings: Settings) -> Settings:
    _validate_database_url(settings)
    _validate_secrets(settings)
    _validate_public_base_url(settings)
    _validate_lifetimes(settings)
    return settings


def load_settings(overrides: Mapping[str, Any] | None = None) -> Settings:
    """Read BRIDGE_* from the environment, optionally overridden, and validate."""
    try:
        settings = Settings(**dict(overrides or {}))
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        raise ConfigurationError(
            "Invalid bridge configuration: " + ", ".join(f"BRIDGE_{name.upper()}" for name in fields) + "."
        ) from None
    return validate_settings(settings)
