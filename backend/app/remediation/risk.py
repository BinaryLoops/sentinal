"""Deterministic remediation risk scoring.

Risk is computed from stored facts only: the target environment and tier, the
catalog's inherent data-loss and availability impact, reversibility, service
dependencies, recent action history and diagnosis confidence. Every point is
explained so an approver can see why a plan is high or critical risk.

Bands: 0-24 low, 25-49 medium, 50-74 high, 75-100 critical.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.enums import (
    RemediationActionStatus,
    RemediationRiskLevel,
    ServiceTier,
)
from app.models.intelligence import ServiceDependency
from app.models.remediation import RemediationAction, RemediationPlan

RISK_BANDS = (
    (25, RemediationRiskLevel.low),
    (50, RemediationRiskLevel.medium),
    (75, RemediationRiskLevel.high),
    (101, RemediationRiskLevel.critical),
)
RISK_ORDER = {
    RemediationRiskLevel.low: 0,
    RemediationRiskLevel.medium: 1,
    RemediationRiskLevel.high: 2,
    RemediationRiskLevel.critical: 3,
}
ENVIRONMENT_POINTS = {"production": 25, "staging": 12, "development": 5, "demo": 5}
TIER_POINTS = {"critical": 20, "high": 12, "standard": 4}
DATA_LOSS_POINTS = {"none": 0, "low": 8, "medium": 18, "high": 30}
AVAILABILITY_POINTS = {"none": 0, "low": 6, "medium": 15, "high": 25}


def _enum_value(value: Any) -> str:
    return value.value if hasattr(value, "value") else str(value)


def level_for_score(score: float) -> RemediationRiskLevel:
    for upper, level in RISK_BANDS:
        if score < upper:
            return level
    return RemediationRiskLevel.critical


def max_risk(*levels: RemediationRiskLevel) -> RemediationRiskLevel:
    return max(levels, key=lambda lvl: RISK_ORDER[lvl])


def risk_at_least(level: RemediationRiskLevel, threshold: RemediationRiskLevel) -> bool:
    return RISK_ORDER[level] >= RISK_ORDER[threshold]


def _dependents(db: Session, service_id: uuid.UUID | None) -> int:
    if service_id is None:
        return 0
    return int(
        db.scalar(
            select(func.count()).select_from(ServiceDependency).where(
                ServiceDependency.depends_on_service_id == service_id
            )
        )
        or 0
    )


def _recent_history(db: Session, target_kind: str, target_id: str | None, now: datetime) -> tuple[int, int]:
    if not target_id:
        return 0, 0
    since_24h = now - timedelta(hours=24)
    since_1h = now - timedelta(hours=1)
    failed = int(
        db.scalar(
            select(func.count())
            .select_from(RemediationAction)
            .where(
                RemediationAction.target_kind == target_kind,
                RemediationAction.target_id == target_id,
                RemediationAction.status == RemediationActionStatus.failed,
                RemediationAction.executed_at >= since_24h,
            )
        )
        or 0
    )
    executed_last_hour = int(
        db.scalar(
            select(func.count())
            .select_from(RemediationAction)
            .where(
                RemediationAction.target_kind == target_kind,
                RemediationAction.target_id == target_id,
                RemediationAction.status == RemediationActionStatus.executed,
                RemediationAction.executed_at >= since_1h,
            )
        )
        or 0
    )
    return failed, executed_last_hour


def score_action(
    db: Session,
    action: dict[str, Any],
    *,
    diagnosis_confidence: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return {score, level, factors} for one validated action dictionary."""
    now = now or datetime.now(UTC)
    factors: list[dict[str, Any]] = []

    def add(factor: str, points: int, explanation: str) -> None:
        if points:
            factors.append({"factor": factor, "points": points, "explanation": explanation})

    env = action.get("target_environment") or "unknown"
    env_points = ENVIRONMENT_POINTS.get(env, 15 if env == "unknown" else 0)
    add("environment", env_points, f"Target environment is {env}.")

    tier = action.get("target_tier")
    tier_points = TIER_POINTS.get(tier or "", 6 if tier is None else 0)
    add("service_tier", tier_points, f"Target service tier is {tier or 'unclassified'}.")

    data_loss = action.get("data_loss_potential", "none")
    add("data_loss", DATA_LOSS_POINTS.get(data_loss, 0), f"Action data-loss potential is {data_loss}.")

    availability = action.get("availability_impact", "low")
    add(
        "availability_impact",
        AVAILABILITY_POINTS.get(availability, 0),
        f"Action availability impact is {availability}.",
    )

    if not action.get("reversible", True):
        add("reversibility", 20, "Action cannot be automatically reversed.")

    if action.get("maintenance_required"):
        add("maintenance", 5, "Action is a maintenance-window operation.")

    dependents = 0
    if action.get("target_kind") == "service" and action.get("target_id"):
        try:
            dependents = _dependents(db, uuid.UUID(str(action["target_id"])))
        except ValueError:
            dependents = 0
    if dependents >= 3:
        add("dependency_impact", 15, f"{dependents} services depend on this target.")
    elif dependents >= 1:
        add("dependency_impact", 8, f"{dependents} service(s) depend on this target.")

    failed, executed_last_hour = _recent_history(
        db, action.get("target_kind", "service"), action.get("target_id"), now
    )
    if failed >= 2:
        add("action_history", 15, f"{failed} failed remediation actions on this target in the last 24 hours.")
    elif failed == 1:
        add("action_history", 8, "1 failed remediation action on this target in the last 24 hours.")
    if executed_last_hour >= 2:
        add("change_pressure", 8, f"{executed_last_hour} actions executed on this target in the last hour.")
    elif executed_last_hour == 1:
        add("change_pressure", 4, "1 action executed on this target in the last hour.")

    if diagnosis_confidence is not None:
        if diagnosis_confidence < 0.4:
            add("diagnosis_confidence", 15, "Diagnosis confidence is below 0.40.")
        elif diagnosis_confidence < 0.7:
            add("diagnosis_confidence", 8, "Diagnosis confidence is below 0.70.")

    score = min(100.0, float(sum(f["points"] for f in factors)))
    return {"score": score, "level": level_for_score(score), "factors": factors}


def score_plan(
    db: Session,
    incident_id: uuid.UUID,
    actions: list[dict[str, Any]],
    *,
    diagnosis_confidence: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Score a whole plan and return the persisted risk explanation."""
    now = now or datetime.now(UTC)
    action_results: list[dict[str, Any]] = []
    for action in actions:
        result = score_action(db, action, diagnosis_confidence=diagnosis_confidence, now=now)
        action_results.append(
            {
                "sequence": action.get("sequence"),
                "action_type": action.get("action_type"),
                "target_name": action.get("target_name"),
                "score": result["score"],
                "level": result["level"].value,
                "factors": result["factors"],
            }
        )

    worst = max((r["score"] for r in action_results), default=0.0)
    plan_factors: list[dict[str, Any]] = []
    service_targets = {
        a.get("target_id") for a in actions if a.get("target_kind") == "service" and a.get("target_id")
    }
    distinct_targets = len({(a.get("target_kind"), a.get("target_id") or a.get("target_name")) for a in actions})
    if distinct_targets >= 4:
        plan_factors.append(
            {"factor": "blast_radius", "points": 15, "explanation": f"{distinct_targets} distinct targets affected."}
        )
    elif distinct_targets >= 2:
        plan_factors.append(
            {"factor": "blast_radius", "points": 8, "explanation": f"{distinct_targets} distinct targets affected."}
        )
    if len(actions) >= 5:
        plan_factors.append(
            {"factor": "plan_length", "points": 12, "explanation": f"Plan contains {len(actions)} actions."}
        )
    elif len(actions) >= 3:
        plan_factors.append(
            {"factor": "plan_length", "points": 6, "explanation": f"Plan contains {len(actions)} actions."}
        )

    raw_score = worst + sum(f["points"] for f in plan_factors)
    score = min(100.0, raw_score)
    level = level_for_score(score)
    worst_level = max(
        (RemediationRiskLevel(r["level"]) for r in action_results), default=RemediationRiskLevel.low
    )
    level = max_risk(level, worst_level)
    return {
        "score": round(score, 1),
        "level": level.value,
        "bands": {"low": "0-24", "medium": "25-49", "high": "50-74", "critical": "75-100"},
        "plan_factors": plan_factors,
        "actions": action_results,
        "summary": _summary(level, score, action_results, plan_factors, diagnosis_confidence),
    }


def _summary(
    level: RemediationRiskLevel,
    score: float,
    action_results: list[dict[str, Any]],
    plan_factors: list[dict[str, Any]],
    confidence: float | None,
) -> str:
    parts = [f"Plan risk is {level.value} ({score:g}/100)."]
    if action_results:
        top = max(action_results, key=lambda r: r["score"])
        parts.append(
            f"Highest-risk action is {top['action_type']} on {top['target_name']} ({top['score']:g})."
        )
    if plan_factors:
        parts.append("Plan factors: " + ", ".join(f"{f['factor']} +{f['points']}" for f in plan_factors) + ".")
    if confidence is not None:
        parts.append(f"Diagnosis confidence is {confidence:.2f}.")
    return " ".join(parts)


def action_risk_for_persist(plan_risk_actions: list[dict], sequence: int) -> dict[str, Any] | None:
    for item in plan_risk_actions:
        if item.get("sequence") == sequence:
            return item
    return None


def plan_has_history(db: Session, plan: RemediationPlan) -> list[RemediationAction]:
    return list(db.scalars(select(RemediationAction).where(RemediationAction.plan_id == plan.id)))
