"""Deterministic escalation rule evaluation.

Policies are pure data (conditions + ordered levels). Triggering is computed only from
stored incident facts; nothing here sends external pages or notifications.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import (
    AlertSeverity,
    AlertStatus,
    CommandRole,
    ExecutionRunStatus,
    IncidentSLOImpactStatus,
    IncidentStatus,
    RemediationPlanStatus,
    VerificationStatus,
)
from app.models.execution import ExecutionRun, ExecutionVerification
from app.models.incident import Incident
from app.models.remediation import RemediationPlan
from app.models.slo import SLOAlert, SLOAlertStatus, SLOIncidentLink

CONDITION_KEYS = (
    "severities",
    "unassigned",
    "no_acknowledgement_minutes",
    "unresolved_time_minutes",
    "slo_at_risk",
    "repeated_failures",
    "failed_remediation",
)

TRIGGER_PRECEDENCE = (
    "failed_remediation",
    "slo_risk",
    "repeated_failures",
    "severity",
    "no_acknowledgement",
    "unassigned",
    "unresolved_time",
)

CONDITION_TO_TRIGGER = {
    "failed_remediation": "failed_remediation",
    "slo_at_risk": "slo_risk",
    "repeated_failures": "repeated_failures",
    "severities": "severity",
    "no_acknowledgement_minutes": "no_acknowledgement",
    "unassigned": "unassigned",
    "unresolved_time_minutes": "unresolved_time",
}

ACTIVE_INCIDENT_STATUSES = (
    IncidentStatus.open,
    IncidentStatus.investigating,
    IncidentStatus.identified,
    IncidentStatus.monitoring,
)

VALID_CHANNELS = ("in_app", "email", "slack", "sms", "pager", "status_page", "webhook")
MAX_LEVELS = 10


@dataclass
class PolicyEvaluation:
    matched: bool
    reasons: list[str]
    matched_keys: list[str]
    trigger: str | None
    fingerprint: str


def _parse_dt(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def validate_conditions(conditions: dict | None) -> dict:
    """Validate and normalise a policy's conditions blob. Raises ValueError on bad input."""
    if conditions is None:
        return {}
    if not isinstance(conditions, dict):
        raise ValueError("Conditions must be an object")
    unknown = sorted(set(conditions) - set(CONDITION_KEYS))
    if unknown:
        raise ValueError(f"Unknown condition(s): {', '.join(unknown)}")
    normalized: dict = {}
    if "severities" in conditions and conditions["severities"] is not None:
        values = conditions["severities"]
        if not isinstance(values, list) or not values:
            raise ValueError("conditions.severities must be a non-empty list")
        allowed = {s.value for s in AlertSeverity}
        cleaned: list[str] = []
        for value in values:
            if str(value) not in allowed:
                raise ValueError(f"Invalid severity: {value}")
            cleaned.append(str(value))
        normalized["severities"] = cleaned
    for flag in ("unassigned", "slo_at_risk", "failed_remediation"):
        if flag in conditions and conditions[flag] is not None:
            if not isinstance(conditions[flag], bool):
                raise ValueError(f"conditions.{flag} must be a boolean")
            normalized[flag] = conditions[flag]
    for minutes_key in ("no_acknowledgement_minutes", "unresolved_time_minutes"):
        if minutes_key in conditions and conditions[minutes_key] is not None:
            value = conditions[minutes_key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 100000:
                raise ValueError(f"conditions.{minutes_key} must be an integer between 1 and 100000")
            normalized[minutes_key] = value
    if "repeated_failures" in conditions and conditions["repeated_failures"] is not None:
        value = conditions["repeated_failures"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 2 or value > 100:
            raise ValueError("conditions.repeated_failures must be an integer between 2 and 100")
        normalized["repeated_failures"] = value
    return normalized


def _parse_uuid(value) -> str | None:
    if value in (None, ""):
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise ValueError(f"Invalid user id: {value}") from None


def validate_levels(levels: list | None) -> list[dict]:
    """Validate and normalise ordered escalation levels. Raises ValueError on bad input."""
    if not isinstance(levels, list) or not levels:
        raise ValueError("At least one escalation level is required")
    if len(levels) > MAX_LEVELS:
        raise ValueError(f"Escalation policies support at most {MAX_LEVELS} levels")
    normalized: list[dict] = []
    valid_roles = {r.value for r in CommandRole}
    for index, raw in enumerate(levels, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"Level {index} must be an object")
        target_role = raw.get("target_role")
        target_user_id = _parse_uuid(raw.get("target_user_id"))
        if target_role in (None, ""):
            target_role = None
        elif str(target_role) not in valid_roles:
            raise ValueError(f"Level {index}: invalid target_role {target_role}")
        else:
            target_role = str(target_role)
        if target_role is None and target_user_id is None:
            raise ValueError(f"Level {index}: target_role or target_user_id is required")
        if target_role is not None and target_user_id is not None:
            raise ValueError(f"Level {index}: provide either target_role or target_user_id, not both")
        timeout = raw.get("timeout_minutes", 15)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1 or timeout > 10080:
            raise ValueError(f"Level {index}: timeout_minutes must be an integer between 1 and 10080")
        channel = str(raw.get("channel") or "in_app")
        if channel not in VALID_CHANNELS:
            raise ValueError(f"Level {index}: invalid channel {channel}")
        normalized.append(
            {
                "level": index,
                "target_role": target_role,
                "target_user_id": target_user_id,
                "channel": channel,
                "timeout_minutes": timeout,
                "description": str(raw.get("description") or "")[:500],
            }
        )
    return normalized


def build_incident_context(db: Session, incident: Incident, now: datetime | None = None) -> dict:
    """Collect deterministic facts used to evaluate escalation conditions."""
    now = now or datetime.now(timezone.utc)
    created_at = _parse_dt(incident.created_at) or now
    acknowledged_at = _parse_dt(incident.acknowledged_at)
    age_minutes = max(0, int((now - created_at).total_seconds() // 60))

    open_slo_links = db.scalar(
        select(func.count())
        .select_from(SLOIncidentLink)
        .where(
            SLOIncidentLink.incident_id == incident.id,
            SLOIncidentLink.status == IncidentSLOImpactStatus.open,
        )
    ) or 0
    open_slo_alerts = db.scalar(
        select(func.count())
        .select_from(SLOAlert)
        .where(
            SLOAlert.linked_incident_id == incident.id,
            SLOAlert.status != SLOAlertStatus.ok,
        )
    ) or 0

    failed_runs = db.scalar(
        select(func.count())
        .select_from(ExecutionRun)
        .where(
            ExecutionRun.incident_id == incident.id,
            ExecutionRun.status.in_(
                [ExecutionRunStatus.failed, ExecutionRunStatus.timed_out]
            ),
        )
    ) or 0
    failed_verifications = db.scalar(
        select(func.count())
        .select_from(ExecutionVerification)
        .join(ExecutionRun, ExecutionRun.id == ExecutionVerification.run_id)
        .where(
            ExecutionRun.incident_id == incident.id,
            ExecutionVerification.status.in_(
                [VerificationStatus.failed, VerificationStatus.regressed]
            ),
        )
    ) or 0
    failed_plans = db.scalar(
        select(func.count())
        .select_from(RemediationPlan)
        .where(
            RemediationPlan.incident_id == incident.id,
            RemediationPlan.status == RemediationPlanStatus.failed,
        )
    ) or 0
    total_failures = int(failed_runs) + int(failed_verifications) + int(failed_plans)

    from app.models.intelligence import IncidentAlert

    open_alerts = db.scalar(
        select(func.count())
        .select_from(IncidentAlert)
        .join(Alert, Alert.id == IncidentAlert.alert_id)
        .where(
            IncidentAlert.incident_id == incident.id,
            Alert.status != AlertStatus.resolved,
        )
    ) or 0

    return {
        "incident_id": str(incident.id),
        "number": incident.number,
        "severity": (
            incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity)
        ),
        "status": (
            incident.status.value if hasattr(incident.status, "value") else str(incident.status)
        ),
        "assigned": incident.assigned_to is not None,
        "acknowledged": acknowledged_at is not None,
        "acknowledged_at": acknowledged_at.isoformat() if acknowledged_at else None,
        "age_minutes": age_minutes,
        "open_slo_links": int(open_slo_links),
        "open_slo_alerts": int(open_slo_alerts),
        "failed_runs": int(failed_runs),
        "failed_verifications": int(failed_verifications),
        "failed_plans": int(failed_plans),
        "total_failures": total_failures,
        "open_alerts": int(open_alerts or 0),
        "active": incident.status in ACTIVE_INCIDENT_STATUSES,
    }


def evaluate_policy(policy, context: dict, now: datetime | None = None) -> PolicyEvaluation:
    """Evaluate a policy's conditions against an incident context."""
    conditions = policy.conditions or {}
    if not conditions:
        return PolicyEvaluation(False, [], [], None, "")

    matched: dict[str, bool] = {}
    reasons: dict[str, str] = {}

    if "severities" in conditions:
        ok = context["severity"] in conditions["severities"]
        matched["severities"] = ok
        reasons["severities"] = (
            f"severity {context['severity']} is in {', '.join(conditions['severities'])}"
            if ok
            else f"severity {context['severity']} is not escalated"
        )
    if "unassigned" in conditions:
        ok = (not context["assigned"]) if conditions["unassigned"] else context["assigned"]
        matched["unassigned"] = ok
        reasons["unassigned"] = (
            "incident has no assignee" if ok and conditions["unassigned"] else
            "incident is assigned" if ok else "assignment state does not match"
        )
    if "no_acknowledgement_minutes" in conditions:
        threshold = conditions["no_acknowledgement_minutes"]
        ok = (not context["acknowledged"]) and context["age_minutes"] >= threshold
        matched["no_acknowledgement_minutes"] = ok
        reasons["no_acknowledgement_minutes"] = (
            f"unacknowledged for {context['age_minutes']} minutes (threshold {threshold})"
            if ok
            else "acknowledged or below threshold"
        )
    if "unresolved_time_minutes" in conditions:
        threshold = conditions["unresolved_time_minutes"]
        ok = context["active"] and context["age_minutes"] >= threshold
        matched["unresolved_time_minutes"] = ok
        reasons["unresolved_time_minutes"] = (
            f"unresolved for {context['age_minutes']} minutes (threshold {threshold})"
            if ok
            else "resolved/closed or below threshold"
        )
    if "slo_at_risk" in conditions:
        has_risk = context["open_slo_links"] > 0 or context["open_slo_alerts"] > 0
        ok = has_risk if conditions["slo_at_risk"] else (not has_risk)
        matched["slo_at_risk"] = ok
        reasons["slo_at_risk"] = (
            "incident is linked to an open SLO impact or SLO alert"
            if ok and conditions["slo_at_risk"]
            else "SLO risk state does not match"
        )
    if "repeated_failures" in conditions:
        threshold = conditions["repeated_failures"]
        ok = context["total_failures"] >= threshold
        matched["repeated_failures"] = ok
        reasons["repeated_failures"] = (
            f"{context['total_failures']} failed remediation attempts (threshold {threshold})"
            if ok
            else f"only {context['total_failures']} failed remediation attempts"
        )
    if "failed_remediation" in conditions:
        has_failure = context["total_failures"] > 0
        ok = has_failure if conditions["failed_remediation"] else (not has_failure)
        matched["failed_remediation"] = ok
        reasons["failed_remediation"] = (
            "a remediation execution or verification failed"
            if ok and conditions["failed_remediation"]
            else "remediation failure state does not match"
        )

    keys = list(matched.keys())
    if policy.match_mode is not None and str(
        getattr(policy.match_mode, "value", policy.match_mode)
    ) == "any":
        is_match = any(matched.values())
    else:
        is_match = all(matched.values()) if keys else False

    matched_keys = [key for key in keys if matched[key]]
    matched_reasons = [reasons[key] for key in matched_keys]

    matched_triggers = {CONDITION_TO_TRIGGER[key] for key in matched_keys if key in CONDITION_TO_TRIGGER}
    trigger_key = None
    for candidate in TRIGGER_PRECEDENCE:
        if candidate in matched_triggers:
            trigger_key = candidate
            break

    fingerprint_payload = {
        "conditions": conditions,
        "values": {
            "severity": context["severity"],
            "status": context["status"],
            "assigned": context["assigned"],
            "acknowledged": context["acknowledged"],
            "open_slo": context["open_slo_links"] > 0 or context["open_slo_alerts"] > 0,
            "failed": context["failed_runs"],
            "failed_verifications": context["failed_verifications"],
            "failed_plans": context["failed_plans"],
        },
        "matched": sorted(matched_keys),
    }
    digest = hashlib.sha1(
        json.dumps(fingerprint_payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:40]

    return PolicyEvaluation(
        matched=is_match,
        reasons=matched_reasons,
        matched_keys=matched_keys,
        trigger=trigger_key,
        fingerprint=digest,
    )


def next_due(activated_at: datetime, timeout_minutes: int) -> datetime:
    return activated_at + timedelta(minutes=int(timeout_minutes))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
