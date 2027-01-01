"""Append-only, hash-chained audit log.

Each row stores the previous row's entry hash and its own
HMAC-SHA-256(key[version], prev_hash + "\\n" + canonical_json(row fields)). The
HMAC key is BRIDGE_AUDIT_HMAC_KEY (or a versioned previous key), separate from
the token pepper and the approval fingerprint key. Verification fails at the
first row that was modified, removed or written with an unknown key version.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from ..db.models import AuditLog

GENESIS_HASH = "0" * 64
# Arbitrary fixed bigint serialising appends so two writers never chain off the same predecessor.
APPEND_SERIALIZATION_LOCK_ID = 0x53454E54494E454C

_logger = logging.getLogger(__name__)


def _canonical_time(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def canonical_payload(row: AuditLog) -> str:
    payload = {
        "action": row.action,
        "channel_key": row.channel_key,
        "details": row.details or {},
        "key_version": row.key_version,
        "occurred_at": _canonical_time(row.occurred_at),
        "outcome": row.outcome,
        "principal_id": str(row.principal_id) if row.principal_id else None,
        "principal_role": row.principal_role,
        "request_id": row.request_id,
        "resource_id": row.resource_id,
        "resource_type": row.resource_type,
        "surface": row.surface,
        "task_id": str(row.task_id) if row.task_id else None,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_entry_hash(key: str, prev_hash: str, row: AuditLog) -> str:
    message = f"{prev_hash}\n{canonical_payload(row)}".encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def append_audit_event(
    session: Session,
    *,
    keys: dict[str, str],
    key_version: str,
    action: str,
    outcome: str,
    surface: str,
    request_id: str | None = None,
    principal_id: uuid.UUID | None = None,
    principal_role: str | None = None,
    channel_key: str | None = None,
    task_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> AuditLog:
    if key_version not in keys:
        raise KeyError(f"no audit HMAC key for version {key_version!r}")
    session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": APPEND_SERIALIZATION_LOCK_ID})
    previous = session.execute(select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)).scalar_one_or_none()
    row = AuditLog(
        occurred_at=occurred_at or datetime.now(timezone.utc),
        request_id=request_id,
        principal_id=principal_id,
        principal_role=principal_role,
        surface=surface,
        action=action,
        channel_key=channel_key,
        task_id=task_id,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=details or {},
        prev_hash=previous or GENESIS_HASH,
        key_version=key_version,
        entry_hash="",
    )
    row.entry_hash = compute_entry_hash(keys[key_version], row.prev_hash, row)
    session.add(row)
    session.flush()
    return row


def append_denial_audit_event(
    session_factory: sessionmaker[Session],
    *,
    keys: dict[str, str],
    key_version: str,
    action: str,
    outcome: str,
    surface: str,
    request_id: str | None = None,
    principal_id: uuid.UUID | None = None,
    principal_role: str | None = None,
    channel_key: str | None = None,
    task_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Commit a denial-path audit event in its own transaction.

    The tools/call dispatcher runs one call in a single transaction; a domain
    denial raises through it and rolls back, discarding any audit row appended
    inside that transaction. Call this before re-raising so the denial record
    survives — the same pattern the HTTP middleware uses for auth failures.
    Never mutates or commits business data: only the audit append runs here.
    """
    try:
        with session_factory() as denial_session, denial_session.begin():
            append_audit_event(
                denial_session,
                keys=keys,
                key_version=key_version,
                action=action,
                outcome=outcome,
                surface=surface,
                request_id=request_id,
                principal_id=principal_id,
                principal_role=principal_role,
                channel_key=channel_key,
                task_id=task_id,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details,
            )
            denial_session.commit()
    except Exception:
        _logger.exception("failed to persist denial audit event (action=%s)", action)


def verify_audit_chain(rows: Iterable[AuditLog], keys: dict[str, str]) -> int | None:
    """Return the id of the first entry that does not verify, or None when intact."""
    expected_prev = GENESIS_HASH
    for row in rows:
        key = keys.get(row.key_version)
        if key is None or row.prev_hash != expected_prev:
            return row.id
        if not hmac.compare_digest(compute_entry_hash(key, row.prev_hash, row), row.entry_hash):
            return row.id
        expected_prev = row.entry_hash
    return None
