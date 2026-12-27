"""Alert normalization, fingerprinting and duplicate suppression.

Every alert path (legacy simulator, probes, Alertmanager, detection engine) produces a
canonical fingerprint. Repeats of an open alert with the same fingerprint update one row
(occurrence counter, last seen, severity escalation, latest evidence) instead of creating
a duplicate. The original source payload is kept alongside the normalized fields.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus

SEVERITY_ORDER: dict[AlertSeverity, int] = {
    AlertSeverity.low: 0,
    AlertSeverity.medium: 1,
    AlertSeverity.high: 2,
    AlertSeverity.critical: 3,
}

SEVERITY_ALIASES: dict[str, AlertSeverity] = {
    "critical": AlertSeverity.critical,
    "fatal": AlertSeverity.critical,
    "disaster": AlertSeverity.critical,
    "page": AlertSeverity.critical,
    "error": AlertSeverity.high,
    "high": AlertSeverity.high,
    "warning": AlertSeverity.medium,
    "warn": AlertSeverity.medium,
    "medium": AlertSeverity.medium,
    "info": AlertSeverity.low,
    "informational": AlertSeverity.low,
    "low": AlertSeverity.low,
    "none": AlertSeverity.low,
}

OPEN_STATUSES = (AlertStatus.open, AlertStatus.acknowledged)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def normalize_severity(raw: Any, default: AlertSeverity = AlertSeverity.medium) -> AlertSeverity:
    if isinstance(raw, AlertSeverity):
        return raw
    key = str(raw or "").strip().lower()
    return SEVERITY_ALIASES.get(key, default)


def max_severity(left: AlertSeverity, right: AlertSeverity) -> AlertSeverity:
    return left if SEVERITY_ORDER[left] >= SEVERITY_ORDER[right] else right


def canonical_labels(labels: dict[str, Any] | None) -> dict[str, str]:
    if not labels:
        return {}
    return {str(key).strip().lower(): str(value).strip() for key, value in sorted(labels.items())}


def compute_fingerprint(namespace: str, parts: dict[str, Any]) -> str:
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(f"{namespace}|{canonical}".encode("utf-8")).hexdigest()
    return f"{namespace}:{digest[:32]}"


def compute_group_key(*parts: Any) -> str:
    return "|".join(str(part) for part in parts if part not in (None, ""))[:200]


@dataclass
class AlertSignal:
    """Source-independent alert input handed to the normalizer."""

    source: AlertSource
    rule: AlertRule
    title: str
    description: str
    severity: AlertSeverity
    fingerprint: str
    group_key: str
    service_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    external_key: str | None = None
    detection_kind: str | None = None
    confidence: float | None = None
    value: float | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    source_payload: dict[str, Any] | None = None
    labels: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime | None = None


class AlertNormalizer:
    def __init__(self, db: Session):
        self.db = db

    def open_by_fingerprint(self, fingerprint: str) -> Alert | None:
        stmt = (
            select(Alert)
            .where(Alert.fingerprint == fingerprint, Alert.status.in_(OPEN_STATUSES))
            .order_by(Alert.created_at.desc())
            .limit(1)
        )
        return self.db.scalars(stmt).first()

    def record(self, signal: AlertSignal) -> tuple[Alert, bool]:
        """Create or update the open alert for ``signal``. Returns (alert, created)."""
        now = ensure_aware(signal.occurred_at) if signal.occurred_at else utcnow()
        alert = self.open_by_fingerprint(signal.fingerprint)
        if alert is None and signal.external_key:
            alert = self.db.scalars(
                select(Alert)
                .where(Alert.external_key == signal.external_key, Alert.status.in_(OPEN_STATUSES))
                .order_by(Alert.created_at.desc())
                .limit(1)
            ).first()
            if alert is not None and alert.fingerprint is None:
                alert.fingerprint = signal.fingerprint

        if alert is not None:
            alert.occurrences = (alert.occurrences or 0) + 1
            alert.last_seen_at = now
            alert.severity = max_severity(alert.severity, signal.severity)
            alert.title = signal.title
            alert.description = signal.description
            alert.group_key = signal.group_key
            if signal.detection_kind is not None:
                alert.detection_kind = signal.detection_kind
            if signal.confidence is not None:
                alert.confidence = signal.confidence
            if signal.value is not None:
                alert.last_value = signal.value
            if signal.evidence:
                alert.evidence = signal.evidence
            if signal.source_payload is not None:
                alert.source_payload = signal.source_payload
            self.db.flush()
            return alert, False

        alert = Alert(
            service_id=signal.service_id,
            target_id=signal.target_id,
            external_key=signal.external_key,
            title=signal.title,
            description=signal.description,
            severity=signal.severity,
            status=AlertStatus.open,
            source=signal.source,
            rule=signal.rule,
            first_seen_at=now,
            last_seen_at=now,
            fingerprint=signal.fingerprint,
            group_key=signal.group_key,
            occurrences=1,
            last_value=signal.value,
            detection_kind=signal.detection_kind,
            confidence=signal.confidence,
            evidence=signal.evidence or {},
            source_payload=signal.source_payload,
        )
        self.db.add(alert)
        self.db.flush()
        return alert, True

    def resolve_by_fingerprint(
        self, fingerprint: str, note: str, now: datetime | None = None
    ) -> Alert | None:
        alert = self.open_by_fingerprint(fingerprint)
        if alert is None:
            return None
        alert.status = AlertStatus.resolved
        alert.resolved_at = now or utcnow()
        alert.resolved_by = None
        alert.resolution_note = note
        self.db.flush()
        return alert
