"""Security event detection and correlation.

Security events are stored in ``security_events`` and deduplicated inside a rolling window.
The monitor deliberately never creates operational incidents, so a security detection can
never feed back into the operational alert/incident pipeline (no recursive incident loops).
It may *link* to an existing operational incident through ``incident_id``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.tenancy import DEFAULT_ORGANIZATION_ID, INCLUDE_ALL_ORGANIZATIONS, session_organization
from app.models.security import SecurityEvent

logger = logging.getLogger("sentinel.security.monitor")

EVENT_TYPES = {
    "repeated_auth_failures": "Repeated authentication failures",
    "account_locked": "Account locked after failed logins",
    "mfa_failure": "Repeated MFA verification failures",
    "authorization_denied": "Repeated authorization denials",
    "privilege_escalation": "Privileged role granted",
    "cross_tenant_access_denied": "Cross-organization resource access attempt",
    "self_approval_attempt": "Self-approval attempted",
    "execution_denied": "Unauthorized remediation execution attempt",
    "token_reuse": "Revoked or expired session token presented",
    "audit_chain_broken": "Security audit chain failed verification",
    "suspicious_ai_action": "AI output rejected by policy validation",
    "prompt_injection": "Prompt-injection pattern in untrusted content",
}

MAX_EVIDENCE_ITEMS = 20


class SecurityMonitor:
    def __init__(self, db: Session):
        self.db = db

    def record(
        self,
        event_type: str,
        *,
        severity: str = "medium",
        title: str | None = None,
        description: str = "",
        dedup_key: str = "",
        evidence: dict | None = None,
        organization_id: uuid.UUID | None = None,
        incident_id: uuid.UUID | None = None,
    ) -> SecurityEvent:
        org = organization_id or session_organization(self.db) or DEFAULT_ORGANIZATION_ID
        now = datetime.now(timezone.utc)
        settings = get_settings()
        window_start = now - timedelta(minutes=settings.security_event_window_minutes)
        key = (dedup_key or event_type)[:200]
        existing = None
        if key:
            existing = self.db.execute(
                select(SecurityEvent)
                .where(
                    SecurityEvent.organization_id == org,
                    SecurityEvent.dedup_key == key,
                    SecurityEvent.status != "resolved",
                    SecurityEvent.last_seen_at >= window_start,
                )
                .order_by(SecurityEvent.last_seen_at.desc())
                .limit(1)
                .execution_options(**{INCLUDE_ALL_ORGANIZATIONS: True})
            ).scalar_one_or_none()
        if existing is not None:
            existing.occurrences += 1
            existing.last_seen_at = now
            merged = dict(existing.evidence or {})
            merged["last"] = evidence or {}
            samples = list(merged.get("samples", []))
            samples.append(evidence or {})
            merged["samples"] = samples[-MAX_EVIDENCE_ITEMS:]
            existing.evidence = merged
            if incident_id and existing.incident_id is None:
                existing.incident_id = incident_id
            if existing.occurrences >= settings.security_denied_event_threshold and existing.severity in {"low", "info"}:
                existing.severity = "high"
            self.db.flush()
            return existing
        event = SecurityEvent(
            organization_id=org,
            event_type=event_type,
            severity=severity,
            status="open",
            title=(title or EVENT_TYPES.get(event_type, event_type))[:200],
            description=description,
            evidence={"first": evidence or {}, "samples": [evidence or {}]},
            dedup_key=key,
            occurrences=1,
            first_seen_at=now,
            last_seen_at=now,
            incident_id=incident_id,
        )
        self.db.add(event)
        self.db.flush()
        return event

    def record_committed(self, event_type: str, **kwargs) -> SecurityEvent | None:
        try:
            event = self.record(event_type, **kwargs)
            self.db.commit()
            return event
        except Exception:  # noqa: BLE001
            self.db.rollback()
            logger.exception("Failed to record security event %s", event_type)
            return None
