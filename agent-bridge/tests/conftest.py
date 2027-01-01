"""Shared fixtures: scratch-database settings and a migrated app."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from agent_bridge.config import Settings

BRIDGE_DIR = Path(__file__).resolve().parents[1]

SCRATCH_DSN = os.environ.get(
    "BRIDGE_TEST_DATABASE_URL",
    "postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_bridge_test",
)


def make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "env": "test",
        "database_url": SecretStr(SCRATCH_DSN),
        "token_pepper": SecretStr("t" * 40),
        "audit_hmac_key": SecretStr("a" * 40),
        "approval_fingerprint_key": SecretStr("f" * 40),
    }
    defaults.update(overrides)
    return Settings.model_validate(defaults)


@pytest.fixture()
def migrated_schema() -> str:
    """Apply the bridge migrations to the scratch database, then return the DSN."""
    config = Config(str(BRIDGE_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", SCRATCH_DSN)
    command.upgrade(config, "head")
    return SCRATCH_DSN


@pytest.fixture()
def settings(migrated_schema: str) -> Settings:
    return make_settings(database_url=SecretStr(migrated_schema))
