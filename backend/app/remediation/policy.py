"""Policy evaluation, risk thresholds, maintenance windows and human approval rules.

Policies are evaluated deterministically and cannot be overridden by an AI proposal.
Evaluation is fail-closed: nothing is allowed unless an enabled policy explicitly
permits it, every high/critical risk plan (and every data-destructive or
irreversible action) always requires human approval, and any deny wins.

Decision precedence across enabled policies: deny > require_approval > allow.
"""
from __future__ import annotations

import fnmatch
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.enums import (
    RemediationActionType,
    RemediationPlanStatus,
    RemediationPolicyDecision,
    RemediationRiskLevel,
)
from app.models.remediation import (
    RemediationAction,
    RemediationExecution,
    RemediationPlan,
    RemediationPolicy,
)
from app.remediation.catalog import ACTION_ORDER, spec_for
from app.security.permissions import role_aliases
from app.remediation.risk import RISK_ORDER, max_risk, risk_at_least

DEFAULT_POLICY_NAME = "default-operations-policy"
ACTIVE_OPERATION_PLAN_STATUSES = (
    RemediationPlanStatus.pending_approval,
    RemediationPlanStatus.approved,
    RemediationPlanStatus.executing,
    RemediationPlanStatus.executed,
)
MANDATORY_APPROVAL_LEVELS = (RemediationRiskLevel.high, RemediationRiskLevel.critical)


def default_policy_values() -> dict[str, Any]:
    return {
        "name": DEFAULT_POLICY_NAME,
        "description": (
            "Default SENTINEL guardrails: all catalog actions, no restricted resources, "
            "production/staging/development/demo allowed, high risk and above requires approval."
        ),
        "enabled": True,
        "priority": 100,
        "permitted_actions": [a.value for a in ACTION_ORDER],
        "restricted_resources": [],
        "allowed_environments": ["production", "staging", "development", "demo"],
        "max_risk_level": RemediationRiskLevel.critical,
        "approval_risk_threshold": RemediationRiskLevel.medium,
        "approver_roles": ["admin"],
        "requester_roles": ["admin", "operator"],
        "allow_self_approval": True,
        "max_operations_per_incident": 3,
        "max_operations_per_hour": 5,
        "maintenance_risk_level": RemediationRiskLevel.medium,
        "maintenance_windows": [],
        "action_expiration_minutes": 60,
        "max_scale_replicas": 6,
        "is_default": True,
    }


def ensure_default_policy(db: Session) -> RemediationPolicy:
    existing = db.scalar(select(RemediationPolicy).order_by(RemediationPolicy.priority.asc()).limit(1))
    if existing is not None:
        return existing
    try:
        with db.begin_nested():
            policy = RemediationPolicy(**default_policy_values())
            db.add(policy)
            db.flush()
        return policy
    except IntegrityError:
        existing = db.scalar(select(RemediationPolicy).order_by(RemediationPolicy.priority.asc()).limit(1))
        if existing is None:
            raise
        return existing


def enabled_policies(db: Session) -> list[RemediationPolicy]:
    policies = list(
        db.scalars(
            select(RemediationPolicy)
            .where(RemediationPolicy.enabled.is_(True))
            .order_by(RemediationPolicy.priority.asc(), RemediationPolicy.name.asc())
        )
    )
    if not policies:
        ensure_default_policy(db)
        db.commit()
        policies = list(
            db.scalars(
                select(RemediationPolicy)
                .where(RemediationPolicy.enabled.is_(True))
                .order_by(RemediationPolicy.priority.asc(), RemediationPolicy.name.asc())
            )
        )
    return policies


def _parse_hhmm(value: Any) -> int | None:
    if not isinstance(value, str) or ":" not in value:
        return None
    try:
        hours, minutes = value.split(":", 1)
        h, m = int(hours), int(minutes)
    except ValueError:
        return None
    if 0 <= h <= 24 and 0 <= m < 60 and not (h == 24 and m != 0):
        return (h % 24) * 60 + m
    return None


def window_open(windows: list[dict], now: datetime) -> bool:
    """True when ``now`` falls inside any maintenance window (UTC, Monday=0)."""
    if not windows:
        return True
    current_day = now.weekday()
    minute_of_day = now.hour * 60 + now.minute
    for window in windows:
        if not isinstance(window, dict):
            continue
        days = window.get("days")
        start = _parse_hhmm(window.get("start"))
        end = _parse_hhmm(window.get("end"))
        if start is None or end is None:
            continue
        if not isinstance(days, list) or not days:
            days = [0, 1, 2, 3, 4, 5, 6]
        try:
            days = {int(d) % 7 for d in days}
        except (TypeError, ValueError):
            continue
        if start == end:
            inside = True
        elif start < end:
            inside = current_day in days and start <= minute_of_day < end
        else:
            inside = (current_day in days and minute_of_day >= start) or (
                ((current_day - 1) % 7) in days and minute_of_day < end
            )
        if inside:
            return True
    return False


def _count_incident_operations(db: Session, incident_id: uuid.UUID, exclude_plan_id: uuid.UUID | None = None) -> int:
    query = (
        select(func.count())
        .select_from(RemediationAction)
        .join(RemediationPlan, RemediationAction.plan_id == RemediationPlan.id)
        .where(
            RemediationPlan.incident_id == incident_id,
            RemediationPlan.status.in_(ACTIVE_OPERATION_PLAN_STATUSES),
        )
    )
    if exclude_plan_id is not None:
        query = query.where(RemediationPlan.id != exclude_plan_id)
    return int(db.scalar(query) or 0)


def _count_hourly_operations(db: Session, now: datetime) -> int:
    since = now - timedelta(hours=1)
    return int(
        db.scalar(
            select(func.count()).select_from(RemediationExecution).where(RemediationExecution.started_at >= since)
        )
        or 0
    )


def evaluate_policy(
    db: Session,
    *,
    actions: list[dict[str, Any]],
    risk_level: RemediationRiskLevel,
    risk_score: float,
    incident_id: uuid.UUID,
    requester_role: str | None,
    now: datetime | None = None,
    exclude_plan_id: uuid.UUID | None = None,
    policies: list[RemediationPolicy] | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    policies = policies if policies is not None else enabled_policies(db)
    checks: list[dict[str, Any]] = []
    reasons: list[dict[str, Any]] = []
    decisions: set[RemediationPolicyDecision] = set()
    approver_roles: set[str] = set()
    allow_self_approval = bool(policies)

    def record(
        policy: RemediationPolicy,
        rule: str,
        outcome: RemediationPolicyDecision,
        message: str,
        code: str | None = None,
    ) -> None:
        checks.append(
            {
                "policy_id": str(policy.id),
                "policy_name": policy.name,
                "rule": rule,
                "outcome": outcome.value,
                "message": message,
            }
        )
        if outcome != RemediationPolicyDecision.allow:
            decisions.add(outcome)
            reasons.append(
                {
                    "code": code or f"{rule}.{outcome.value}",
                    "rule": rule,
                    "outcome": outcome.value,
                    "message": message,
                    "policy_id": str(policy.id),
                    "policy_name": policy.name,
                }
            )

    if not policies:
        return {
            "decision": RemediationPolicyDecision.deny.value,
            "approval_required": False,
            "policy_id": None,
            "policy_name": None,
            "approver_roles": [],
            "allow_self_approval": False,
            "reasons": [
                {
                    "code": "policy.none",
                    "rule": "policy_presence",
                    "outcome": "deny",
                    "message": "No enabled remediation policy permits this action.",
                    "policy_id": None,
                    "policy_name": None,
                }
            ],
            "checks": [],
            "evaluated_at": now.isoformat(),
            "risk_level": risk_level.value,
            "risk_score": risk_score,
        }

    incident_ops = _count_incident_operations(db, incident_id, exclude_plan_id)
    hourly_ops = _count_hourly_operations(db, now)

    for policy in policies:
        approver_roles.update(str(r) for r in (policy.approver_roles or []))
        allow_self_approval = allow_self_approval and bool(policy.allow_self_approval)

        # Requester authorization (role aliases are resolved so legacy and RBAC names both match).
        permitted_requesters = {
            spelling for value in (policy.requester_roles or []) for spelling in role_aliases(value)
        }
        if requester_role is not None and not (role_aliases(requester_role) & permitted_requesters):
            record(
                policy,
                "requester_roles",
                RemediationPolicyDecision.deny,
                f"Role '{requester_role}' is not permitted to request remediation under policy '{policy.name}'.",
                "requester.unauthorized",
            )
        else:
            record(policy, "requester_roles", RemediationPolicyDecision.allow, "Requester role is permitted.")

        # Permitted actions.
        permitted = set(policy.permitted_actions or [])
        blocked_actions = sorted({a.get("action_type") for a in actions if a.get("action_type") not in permitted})
        if blocked_actions:
            record(
                policy,
                "permitted_actions",
                RemediationPolicyDecision.deny,
                f"Action(s) not permitted by policy '{policy.name}': {', '.join(str(b) for b in blocked_actions)}.",
                "actions.not_permitted",
            )
        else:
            record(policy, "permitted_actions", RemediationPolicyDecision.allow, "All actions are permitted.")

        # Restricted resources.
        restricted = [str(r) for r in (policy.restricted_resources or [])]
        matched: list[str] = []
        for action in actions:
            names = {str(action.get("target_name") or ""), str(action.get("target_id") or "")}
            for pattern in restricted:
                for name in names:
                    if name and fnmatch.fnmatchcase(name, pattern):
                        matched.append(f"{name} matches {pattern}")
        if matched:
            record(
                policy,
                "restricted_resources",
                RemediationPolicyDecision.deny,
                f"Target resource is restricted by policy '{policy.name}': {'; '.join(sorted(set(matched)))}.",
                "resources.restricted",
            )
        else:
            record(policy, "restricted_resources", RemediationPolicyDecision.allow, "No target is restricted.")

        # Environment restrictions.
        allowed_envs = set(str(e) for e in (policy.allowed_environments or []))
        bad_envs = sorted(
            {
                str(a.get("target_environment") or "unknown")
                for a in actions
                if allowed_envs and str(a.get("target_environment") or "unknown") not in allowed_envs
            }
        )
        if bad_envs:
            record(
                policy,
                "allowed_environments",
                RemediationPolicyDecision.deny,
                f"Environment(s) not allowed by policy '{policy.name}': {', '.join(bad_envs)}.",
                "environment.restricted",
            )
        else:
            record(policy, "allowed_environments", RemediationPolicyDecision.allow, "Environments are allowed.")

        # Risk threshold.
        if RISK_ORDER[risk_level] > RISK_ORDER[RemediationRiskLevel(policy.max_risk_level)]:
            record(
                policy,
                "max_risk_level",
                RemediationPolicyDecision.deny,
                f"Risk level '{risk_level.value}' exceeds the maximum '{RemediationRiskLevel(policy.max_risk_level).value}' allowed by policy '{policy.name}'.",
                "risk.exceeds_maximum",
            )
        else:
            record(policy, "max_risk_level", RemediationPolicyDecision.allow, "Risk level is within policy limits.")

        # Approval requirements: threshold plus non-bypassable mandatory rules.
        approval_reasons: list[str] = []
        threshold = RemediationRiskLevel(policy.approval_risk_threshold)
        if risk_at_least(risk_level, threshold):
            approval_reasons.append(f"risk level {risk_level.value} meets or exceeds approval threshold {threshold.value}")
        if risk_at_least(risk_level, MANDATORY_APPROVAL_LEVELS[0]):
            approval_reasons.append(f"{risk_level.value}-risk actions always require human approval")
        if any(a.get("data_loss_potential") in ("medium", "high") for a in actions):
            approval_reasons.append("plan includes an action with medium or high data-loss potential")
        if any(a.get("reversible") is False for a in actions):
            approval_reasons.append("plan includes an irreversible action")
        if approval_reasons:
            record(
                policy,
                "approval_requirement",
                RemediationPolicyDecision.require_approval,
                f"Approval required: {'; '.join(dict.fromkeys(approval_reasons))}.",
                "approval.required",
            )
        else:
            record(policy, "approval_requirement", RemediationPolicyDecision.allow, "Approval is not required.")

        # Operation limits.
        max_incident = int(policy.max_operations_per_incident)
        if incident_ops + len(actions) > max_incident:
            record(
                policy,
                "max_operations_per_incident",
                RemediationPolicyDecision.deny,
                f"Plan would exceed the limit of {max_incident} operations per incident ({incident_ops} already active).",
                "operations.incident_limit",
            )
        else:
            record(policy, "max_operations_per_incident", RemediationPolicyDecision.allow, "Incident operation limit is respected.")

        max_hourly = int(policy.max_operations_per_hour)
        if hourly_ops + len(actions) > max_hourly:
            record(
                policy,
                "max_operations_per_hour",
                RemediationPolicyDecision.deny,
                f"Plan would exceed the limit of {max_hourly} operations per hour ({hourly_ops} executed in the last hour).",
                "operations.hourly_limit",
            )
        else:
            record(policy, "max_operations_per_hour", RemediationPolicyDecision.allow, "Hourly operation limit is respected.")

        # Scale limits.
        scale_limits = [
            a for a in actions
            if a.get("action_type") == RemediationActionType.scale_service.value
            and int((a.get("parameters") or {}).get("replicas", 0)) > int(policy.max_scale_replicas)
        ]
        if scale_limits:
            record(
                policy,
                "max_scale_replicas",
                RemediationPolicyDecision.deny,
                f"Requested replica count exceeds the policy maximum of {policy.max_scale_replicas}.",
                "scale.limit",
            )
        else:
            record(policy, "max_scale_replicas", RemediationPolicyDecision.allow, "Scale limits are respected.")

        # Maintenance windows.
        windows = list(policy.maintenance_windows or [])
        maintenance_level = RemediationRiskLevel(policy.maintenance_risk_level)
        needs_window = any(a.get("maintenance_required") for a in actions) and risk_at_least(
            risk_level, maintenance_level
        )
        if needs_window and not window_open(windows, now):
            record(
                policy,
                "maintenance_windows",
                RemediationPolicyDecision.deny,
                f"Action requires a maintenance window; no window is open at {now.isoformat()} under policy '{policy.name}'.",
                "maintenance_window.closed",
            )
        else:
            record(
                policy,
                "maintenance_windows",
                RemediationPolicyDecision.allow,
                "Maintenance window requirement is satisfied." if needs_window else "No maintenance window required.",
            )

    if RemediationPolicyDecision.deny in decisions:
        decision = RemediationPolicyDecision.deny
    elif RemediationPolicyDecision.require_approval in decisions:
        decision = RemediationPolicyDecision.require_approval
    else:
        decision = RemediationPolicyDecision.allow

    deciding_policy = None
    for policy in policies:
        if any(
            c["policy_id"] == str(policy.id) and c["outcome"] == decision.value for c in checks
        ):
            deciding_policy = policy
            break

    return {
        "decision": decision.value,
        "approval_required": decision == RemediationPolicyDecision.require_approval,
        "policy_id": str(deciding_policy.id) if deciding_policy else (str(policies[0].id) if policies else None),
        "policy_name": deciding_policy.name if deciding_policy else (policies[0].name if policies else None),
        "approver_roles": sorted(approver_roles),
        "allow_self_approval": allow_self_approval,
        "reasons": reasons,
        "checks": checks,
        "evaluated_at": now.isoformat(),
        "risk_level": risk_level.value,
        "risk_score": risk_score,
    }


def validate_policy_payload(payload: dict[str, Any]) -> list[dict]:
    """Validate a policy write. Raises nothing: returns field errors."""
    errors: list[dict] = []
    permitted = payload.get("permitted_actions")
    if permitted is not None:
        if not isinstance(permitted, list):
            errors.append({"field": "permitted_actions", "message": "Must be a list of action types."})
        else:
            for action in permitted:
                if not spec_for(action):
                    errors.append(
                        {"field": "permitted_actions", "message": f"Unknown action type '{action}'."}
                    )
    for field_name in ("restricted_resources", "allowed_environments"):
        value = payload.get(field_name)
        if value is not None and (not isinstance(value, list) or not all(isinstance(v, str) for v in value)):
            errors.append({"field": field_name, "message": "Must be a list of strings."})
    for field_name in ("approver_roles", "requester_roles"):
        value = payload.get(field_name)
        if value is not None and (not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value)):
            errors.append({"field": field_name, "message": "Must be a non-empty list of role names."})
    for field_name in ("max_risk_level", "approval_risk_threshold", "maintenance_risk_level"):
        value = payload.get(field_name)
        if value is not None and value not in ("low", "medium", "high", "critical"):
            errors.append({"field": field_name, "message": "Unknown risk level."})
    windows = payload.get("maintenance_windows")
    if windows is not None:
        if not isinstance(windows, list):
            errors.append({"field": "maintenance_windows", "message": "Must be a list of windows."})
        else:
            for idx, window in enumerate(windows):
                if not isinstance(window, dict):
                    errors.append({"field": f"maintenance_windows.{idx}", "message": "Window must be an object."})
                    continue
                days = window.get("days")
                if not isinstance(days, list) or not days or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
                    errors.append(
                        {"field": f"maintenance_windows.{idx}.days", "message": "days must list integers 0 (Mon) to 6 (Sun)."}
                    )
                if _parse_hhmm(window.get("start")) is None or _parse_hhmm(window.get("end")) is None:
                    errors.append(
                        {"field": f"maintenance_windows.{idx}", "message": "start and end must be HH:MM (UTC)."}
                    )
    for field_name in (
        "max_operations_per_incident",
        "max_operations_per_hour",
        "action_expiration_minutes",
        "max_scale_replicas",
    ):
        value = payload.get(field_name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 100):
            errors.append({"field": field_name, "message": "Must be an integer between 1 and 100."})
    return errors


def expiry_for(policy_decision: dict[str, Any], policies: list[RemediationPolicy], now: datetime) -> datetime:
    minutes = min((int(p.action_expiration_minutes) for p in policies), default=60)
    policy_id = policy_decision.get("policy_id")
    for policy in policies:
        if str(policy.id) == str(policy_id):
            minutes = int(policy.action_expiration_minutes)
            break
    return now + timedelta(minutes=minutes)
