"""Shared runtime objects for one bridge process."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .db.session import create_bridge_engine, create_session_factory
from .logging import Redactor, configure_logging


@dataclass
class BridgeContext:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    redactor: Redactor
    logger: logging.Logger
    audit_keys: dict[str, str]
    audit_key_version: str


def build_context(settings: Settings) -> BridgeContext:
    redactor = Redactor()
    if settings.database_url is not None:
        redactor.register(settings.database_url.get_secret_value())
    if settings.token_pepper is not None:
        redactor.register(settings.token_pepper.get_secret_value())
    for key in settings.audit_keys().values():
        redactor.register(key)
    for key in settings.approval_fingerprint_keys().values():
        redactor.register(key)
    logger = configure_logging("INFO", redactor)
    engine = create_bridge_engine(settings.database_url.get_secret_value())
    return BridgeContext(
        settings=settings,
        engine=engine,
        session_factory=create_session_factory(engine),
        redactor=redactor,
        logger=logger,
        audit_keys=settings.audit_keys(),
        audit_key_version=settings.audit_hmac_key_version,
    )
