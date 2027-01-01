"""Deterministic `resilience-v1` service resilience scoring.

Pure functions: callers pass plain dicts/lists, nothing here opens a database
session or reads the clock. The score is an aggregate heuristic, not a
measurement or prediction of achieved availability.

Component inputs (each may be ``None`` to mean "no data", which contributes 0
points and adds its weight to ``missing_weight``):

- ``slo``: ``{"has_slo": bool, "budget_remaining_percent": float | None}``
- ``findings``: list of finding dicts with ``category``, ``type``,
  ``severity``, ``status``
- ``backup``: ``{"targets_total": int, "targets_covered": int,
  "runs_in_window": int, "runs_succeeded": int,
  "latest_success_verified": bool}``
- ``recovery``: ``{"has_approved_plan": bool,
  "drill_met_objective": bool, "restore_validation_passed": bool}``
- ``dependencies``: ``{"critical_total": int, "critical_resilient": int}``
- ``observability``: ``{"monitoring_enabled": bool,
  "telemetry_healthy": bool, "profile_present": bool}``
"""

from __future__ import annotations

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.reliability.constants import (
    LOW_CONFIDENCE_MISSING_WEIGHT,
    OBSERVABILITY_POINTS,
    RECOVERY_READINESS_POINTS,
    REDUNDANCY_SEVERITY_DEDUCTIONS,
    RUNTIME_CONTROL_SEVERITY_DEDUCTIONS,
    SCORE_GRADE_BANDS,
    SCORE_GRADE_FALLBACK,
    SCORE_MAX,
    SCORE_MIN,
    SCORE_METHOD_VERSION,
    SCORE_WEIGHTS,
)

REDUNDANCY_CATEGORIES = frozenset({"availability", "dependency"})
RUNTIME_CONTROL_FINDING_TYPES = frozenset(
    {"resilience_control_gap", "resilience_control_unknown"}
)
OPEN_FINDING_STATUS = "open"

ComponentResult = tuple[int, list[str], bool]


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _round_half_up(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _clamp(points: int, maximum: int) -> int:
    return max(SCORE_MIN, min(maximum, points))


def confidence_for_missing_weight(missing_weight: float) -> str:
    return "low" if float(missing_weight) > LOW_CONFIDENCE_MISSING_WEIGHT else "normal"


def grade_for_score(score: int) -> str:
    # Bands are display labels (A/B/C/D/F); the stored ResilienceGrade enum is
    # lowercase, so the grade returned here is the enum value.
    for grade, minimum in SCORE_GRADE_BANDS:
        if score >= minimum:
            return str(grade).lower()
    return str(SCORE_GRADE_FALLBACK).lower()


def score_availability(slo: dict | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["availability"]
    if (
        not slo
        or not slo.get("has_slo")
        or slo.get("budget_remaining_percent") is None
    ):
        return 0, ["availability_slo_missing"], True
    budget = float(slo["budget_remaining_percent"])
    if budget >= 50:
        return weight, [], False
    if budget <= 0:
        return 0, ["availability_budget_exhausted"], False
    return _clamp(_round_half_up(weight * budget / 50.0), weight), [], False


def score_redundancy(findings: list[dict] | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["redundancy"]
    if findings is None:
        return 0, ["redundancy_findings_missing"], True
    deduction = 0
    for finding in findings:
        if _enum_value(finding.get("status")) != OPEN_FINDING_STATUS:
            continue
        if _enum_value(finding.get("category")) not in REDUNDANCY_CATEGORIES:
            continue
        deduction += REDUNDANCY_SEVERITY_DEDUCTIONS.get(
            _enum_value(finding.get("severity")), 0
        )
    return _clamp(weight - deduction, weight), [], False


def score_backup_coverage(backup: dict | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["backup_coverage"]
    if not backup or int(backup.get("targets_total") or 0) <= 0:
        return 0, ["backup_targets_missing"], True
    gaps: list[str] = []
    total = int(backup["targets_total"])
    covered = int(backup.get("targets_covered") or 0)
    coverage_share = min(1.0, max(0.0, covered / total))
    runs = int(backup.get("runs_in_window") or 0)
    if runs <= 0:
        gaps.append("backup_runs_missing")
        success_share = 0.0
    else:
        succeeded = int(backup.get("runs_succeeded") or 0)
        success_share = min(1.0, max(0.0, succeeded / runs))
    verified_share = 1.0 if backup.get("latest_success_verified") else 0.0
    raw = weight * (0.5 * coverage_share + 0.3 * success_share + 0.2 * verified_share)
    return _clamp(_round_half_up(raw), weight), gaps, False


def score_recovery_readiness(recovery: dict | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["recovery_readiness"]
    if recovery is None:
        return 0, ["recovery_evidence_missing"], True
    gaps: list[str] = []
    points = 0
    if recovery.get("has_approved_plan"):
        points += RECOVERY_READINESS_POINTS["approved_plan"]
    else:
        gaps.append("approved_dr_plan_missing")
    if recovery.get("drill_met_objective"):
        points += RECOVERY_READINESS_POINTS["drill_met_objective"]
    else:
        gaps.append("drill_objective_missing")
    if recovery.get("restore_validation_passed"):
        points += RECOVERY_READINESS_POINTS["restore_validation_passed"]
    else:
        gaps.append("restore_validation_missing")
    return _clamp(points, weight), gaps, False


def score_dependency_resilience(dependencies: dict | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["dependency_resilience"]
    if dependencies is None or dependencies.get("critical_total") is None:
        return 0, ["dependency_data_missing"], True
    total = int(dependencies["critical_total"])
    resilient = int(dependencies.get("critical_resilient") or 0)
    if total <= 0:
        return weight, [], False
    share = min(1.0, max(0.0, resilient / total))
    return _clamp(_round_half_up(weight * share), weight), [], False


def score_runtime_controls(findings: list[dict] | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["runtime_resilience_controls"]
    if findings is None:
        return 0, ["runtime_control_findings_missing"], True
    deduction = 0
    for finding in findings:
        if _enum_value(finding.get("status")) != OPEN_FINDING_STATUS:
            continue
        if _enum_value(finding.get("type")) not in RUNTIME_CONTROL_FINDING_TYPES:
            continue
        deduction += RUNTIME_CONTROL_SEVERITY_DEDUCTIONS.get(
            _enum_value(finding.get("severity")), 0
        )
    return _clamp(weight - deduction, weight), [], False


def score_observability(observability: dict | None) -> ComponentResult:
    weight = SCORE_WEIGHTS["observability"]
    if observability is None:
        return 0, ["observability_evidence_missing"], True
    points = 0
    gaps: list[str] = []
    for key in ("monitoring_enabled", "telemetry_healthy", "profile_present"):
        if observability.get(key):
            points += OBSERVABILITY_POINTS[key]
        else:
            gaps.append(f"observability_{key}_missing")
    return _clamp(points, weight), gaps, False


def score_service(
    *,
    slo: dict | None,
    findings: list[dict] | None,
    backup: dict | None,
    recovery: dict | None,
    dependencies: dict | None,
    observability: dict | None,
) -> dict:
    components = {
        "availability": (score_availability, slo),
        "redundancy": (score_redundancy, findings),
        "backup_coverage": (score_backup_coverage, backup),
        "recovery_readiness": (score_recovery_readiness, recovery),
        "dependency_resilience": (score_dependency_resilience, dependencies),
        "runtime_resilience_controls": (score_runtime_controls, findings),
        "observability": (score_observability, observability),
    }
    subscores: dict[str, int] = {}
    data_gaps: list[str] = []
    missing_weight = 0
    for name, (scorer, value) in components.items():
        points, gaps, primary_missing = scorer(value)
        subscores[name] = points
        data_gaps.extend(gaps)
        if primary_missing:
            missing_weight += SCORE_WEIGHTS[name]

    overall = max(SCORE_MIN, min(SCORE_MAX, sum(subscores.values())))
    normalized_findings = [
        {
            "category": _enum_value(f.get("category")),
            "type": _enum_value(f.get("type")),
            "severity": _enum_value(f.get("severity")),
            "status": _enum_value(f.get("status")),
        }
        for f in (findings or [])
    ]
    inputs = {
        "slo": slo,
        "findings": normalized_findings if findings is not None else None,
        "backup": backup,
        "recovery": recovery,
        "dependencies": dependencies,
        "observability": observability,
    }
    fingerprint_payload = {
        "method_version": SCORE_METHOD_VERSION,
        "weights": SCORE_WEIGHTS,
        "inputs": inputs,
    }
    return {
        "method_version": SCORE_METHOD_VERSION,
        "subscores": subscores,
        "weights": dict(SCORE_WEIGHTS),
        "overall_score": overall,
        "grade": grade_for_score(overall),
        "confidence": confidence_for_missing_weight(missing_weight),
        "missing_weight": missing_weight,
        "inputs": inputs,
        "data_gaps": data_gaps,
        "inputs_fingerprint": hashlib.sha256(
            canonical_json(fingerprint_payload).encode()
        ).hexdigest(),
    }
