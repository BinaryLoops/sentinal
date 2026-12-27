"""Append-only, hash-chained and HMAC-signed security audit log.

Each entry stores the hash of its canonical payload chained to the previous entry hash of the
same organization (``prev_hash``) and an HMAC-SHA256 signature over that hash made with a
purpose-derived key. Editing, deleting or re-ordering any entry breaks either the hash chain
or the signature and is reported by :meth:`SecurityAuditService.verify_chain`.

A PostgreSQL transaction-scoped advisory lock serialises appends so concurrent requests cannot
fork the chain.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.secrets import audit_hmac_key
from app.core.tenancy import (
    DEFAULT_ORGANIZATION_ID,
    INCLUDE_ALL_ORGANIZATIONS,
    session_organization,
)
from app.models.security import SecurityAuditEvent

logger = logging.getLogger("sentinel.security.audit")

GENESIS_HASH = "0" * 64
ADVISORY_LOCK_ID = int.from_bytes(b"SENA", "big")
EXPORT_LIMIT = 10000


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def entry_payload(event: SecurityAuditEvent) -> dict:
    return {
        "id": str(event.id),
        "seq": event.seq,
        "organization_id": str(event.organization_id),
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else "",
        "actor_email": event.actor_email,
        "actor_role": event.actor_role,
        "event_type": event.event_type,
        "outcome": event.outcome,
        "severity": event.severity,
        "ip_address": event.ip_address,
        "user_agent": event.user_agent,
        "request_id": event.request_id,
        "resource_type": event.resource_type,
        "resource_id": event.resource_id,
        "details": event.details or {},
        "created_at": event.created_at.isoformat() if event.created_at else "",
    }


def compute_entry_hash(prev_hash: str, payload: dict) -> str:
    material = prev_hash.encode("utf-8") + b"|" + _canonical(payload)
    return hashlib.sha256(material).hexdigest()


def compute_signature(entry_hash: str) -> str:
    return hmac.new(audit_hmac_key(), entry_hash.encode("utf-8"), hashlib.sha256).hexdigest()


class SecurityAuditService:
    def __init__(self, db: Session):
        self.db = db

    def record(
        self,
        *,
        event_type: str,
        outcome: str = "success",
        severity: str = "info",
        actor=None,
        actor_email: str = "",
        actor_role: str = "",
        ip_address: str = "",
        user_agent: str = "",
        request_id: str = "",
        resource_type: str = "",
        resource_id: str = "",
        details: dict | None = None,
        organization_id: uuid.UUID | None = None,
    ) -> SecurityAuditEvent | None:
        if not get_settings().security_audit_enabled:
            return None
        org = (
            organization_id
            or (getattr(actor, "organization_id", None) if actor is not None else None)
            or session_organization(self.db)
            or DEFAULT_ORGANIZATION_ID
        )
        if actor is not None:
            actor_email = actor_email or getattr(actor, "email", "") or ""
            actor_role = actor_role or getattr(actor, "role", "") or ""
        self.db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": ADVISORY_LOCK_ID})
        previous = self.db.execute(
            select(SecurityAuditEvent)
            .where(SecurityAuditEvent.organization_id == org)
            .order_by(SecurityAuditEvent.seq.desc())
            .limit(1)
            .execution_options(**{INCLUDE_ALL_ORGANIZATIONS: True})
        ).scalar_one_or_none()
        prev_hash = previous.entry_hash if previous is not None else GENESIS_HASH

        event = SecurityAuditEvent(
            id=uuid.uuid4(),
            organization_id=org,
            actor_user_id=getattr(actor, "id", None),
            actor_email=(actor_email or "")[:255],
            actor_role=(actor_role or "")[:32],
            event_type=event_type[:80],
            outcome=outcome[:16],
            severity=severity[:16],
            ip_address=(ip_address or "")[:64],
            user_agent=(user_agent or "")[:255],
            request_id=(request_id or "")[:64],
            resource_type=(resource_type or "")[:64],
            resource_id=(resource_id or "")[:64],
            details=details or {},
            prev_hash=prev_hash,
            entry_hash="pending",
            signature="pending",
            created_at=datetime.now(timezone.utc),
        )
        self.db.add(event)
        self.db.flush()
        payload = entry_payload(event)
        event.entry_hash = compute_entry_hash(prev_hash, payload)
        event.signature = compute_signature(event.entry_hash)
        self.db.flush()
        return event

    def record_committed(self, **kwargs) -> SecurityAuditEvent | None:
        """Persist an audit entry in its own committed unit of work.

        Used on failure paths (failed logins, denied requests) where the request's main
        transaction is rolled back when the error is raised.
        """
        try:
            event = self.record(**kwargs)
            self.db.commit()
            return event
        except Exception:  # noqa: BLE001
            self.db.rollback()
            logger.exception("Failed to write security audit event %s", kwargs.get("event_type"))
            return None

    def verify_chain(self, organization_id: uuid.UUID) -> dict:
        rows = list(
            self.db.execute(
                select(SecurityAuditEvent)
                .where(SecurityAuditEvent.organization_id == organization_id)
                .order_by(SecurityAuditEvent.seq.asc())
                .execution_options(**{INCLUDE_ALL_ORGANIZATIONS: True})
            ).scalars()
        )
        prev = GENESIS_HASH
        key = audit_hmac_key()
        checked = 0
        for event in rows:
            checked += 1
            expected_hash = compute_entry_hash(prev, entry_payload(event))
            expected_signature = hmac.new(key, expected_hash.encode("utf-8"), hashlib.sha256).hexdigest()
            if event.prev_hash != prev:
                return self._result(False, checked, event.seq, "chain_link_mismatch", prev)
            if not hmac.compare_digest(event.entry_hash, expected_hash):
                return self._result(False, checked, event.seq, "entry_hash_mismatch", prev)
            if not hmac.compare_digest(event.signature, expected_signature):
                return self._result(False, checked, event.seq, "signature_mismatch", prev)
            prev = event.entry_hash
        return self._result(True, checked, None, None, prev, total=len(rows))

    @staticmethod
    def _result(valid: bool, checked: int, bad_seq: int | None, reason: str | None, head_hash: str, total: int = 0) -> dict:
        return {
            "valid": valid,
            "checked": checked,
            "total": total or checked,
            "first_invalid_seq": bad_seq,
            "failure_reason": reason,
            "head_hash": head_hash,
            "algorithm": "sha256-chain+hmac-sha256",
        }
