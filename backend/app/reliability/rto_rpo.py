"""RTO/RPO arithmetic and objective evaluation (pure, deterministic).

All minute values are rounded to 1 decimal using half-up rounding. Missing
timestamps never produce a guessed value: they yield ``None`` and a data gap.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import ROUND_HALF_UP, Decimal

from app.reliability.constants import (
    DEFAULT_DRILL_CADENCE_DAYS,
    OBJECTIVE_STALE_HOURS,
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt_timezone.utc)
    return value.astimezone(dt_timezone.utc)


def _round1(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _minutes_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (_as_utc(end) - _as_utc(start)).total_seconds() / 60.0
    return _round1(delta)


def rto_achieved_minutes(
    started_at: datetime | None, completed_at: datetime | None
) -> float | None:
    """(completed_at - started_at) in minutes, floored at 0, 1 decimal half-up."""
    value = _minutes_between(started_at, completed_at)
    if value is None:
        return None
    return round(max(0.0, value), 1)


def rto_from_failure_declaration(
    failure_declared_at: datetime | None, completed_at: datetime | None
) -> float | None:
    return rto_achieved_minutes(failure_declared_at, completed_at)


def rpo_achieved_minutes(
    failure_declared_at: datetime | None,
    last_recoverable_data_point_at: datetime | None,
) -> float | None:
    """max(0, failure_declared_at - last recoverable data point) in minutes."""
    value = _minutes_between(last_recoverable_data_point_at, failure_declared_at)
    if value is None:
        return None
    return round(max(0.0, value), 1)


def evaluate_rto(
    achieved_minutes: float | None, target_minutes: int | float | None
) -> dict:
    if achieved_minutes is None or target_minutes is None:
        return {
            "status": "unknown",
            "objective_met": None,
            "achieved_minutes": achieved_minutes,
            "target_minutes": target_minutes,
            "data_gaps": ["rto_measurement_missing"],
        }
    achieved = float(achieved_minutes)
    target = float(target_minutes)
    met = achieved <= target
    return {
        "status": "met" if met else "missed",
        "objective_met": met,
        "achieved_minutes": round(achieved, 1),
        "target_minutes": target,
        "data_gaps": [],
    }


def evaluate_rpo(
    achieved_minutes: float | None, target_minutes: int | float | None
) -> dict:
    if achieved_minutes is None or target_minutes is None:
        return {
            "status": "unknown",
            "objective_met": None,
            "achieved_minutes": achieved_minutes,
            "target_minutes": target_minutes,
            "data_gaps": ["rpo_measurement_missing"],
        }
    achieved = float(achieved_minutes)
    target = float(target_minutes)
    met = achieved <= target
    return {
        "status": "met" if met else "missed",
        "objective_met": met,
        "achieved_minutes": round(achieved, 1),
        "target_minutes": target,
        "data_gaps": [],
    }


def combine_objectives(
    rto_result: dict, rpo_result: dict
) -> dict:
    """Overall objective: met only when both are known and within target."""
    rto_status = rto_result.get("status")
    rpo_status = rpo_result.get("status")
    data_gaps = list(rto_result.get("data_gaps", [])) + list(
        rpo_result.get("data_gaps", [])
    )
    if rto_status == "missed" or rpo_status == "missed":
        status = "missed"
        objective_met: bool | None = False
    elif rto_status == "met" and rpo_status == "met":
        status = "met"
        objective_met = True
    elif rto_status == "unknown" and rpo_status == "unknown":
        status = "unknown"
        objective_met = None
    else:
        status = "inconclusive"
        objective_met = None
        if rto_status == "unknown":
            data_gaps.append("rto_unknown")
        if rpo_status == "unknown":
            data_gaps.append("rpo_unknown")
    return {
        "status": status,
        "objective_met": objective_met,
        "rto": rto_result,
        "rpo": rpo_result,
        "data_gaps": sorted(set(data_gaps)),
    }


def evaluate_drill_result(
    *,
    started_at: datetime | None,
    completed_at: datetime | None,
    failure_declared_at: datetime | None,
    last_recoverable_data_point_at: datetime | None,
    rto_target_minutes: int | float | None,
    rpo_target_minutes: int | float | None,
) -> dict:
    """Guided execution / restore validation objective evaluation."""
    rto_start = failure_declared_at or started_at
    rto_achieved = rto_achieved_minutes(rto_start, completed_at)
    rpo_value = rpo_achieved_minutes(failure_declared_at, last_recoverable_data_point_at)
    rto_result = evaluate_rto(rto_achieved, rto_target_minutes)
    rpo_result = evaluate_rpo(rpo_value, rpo_target_minutes)
    combined = combine_objectives(rto_result, rpo_result)
    if combined["status"] == "met":
        drill_status = "passed"
    elif combined["status"] == "missed":
        drill_status = "failed"
    else:
        drill_status = "inconclusive"
    return {
        **combined,
        "drill_status": drill_status,
        "rto_achieved_minutes": rto_achieved,
        "rpo_achieved_minutes": rpo_value,
    }


def evaluate_objective(
    *,
    achieved_minutes: float | None,
    target_minutes: int | float | None,
    measured_at: datetime | None = None,
    now: datetime | None = None,
    tier_default_target: bool = False,
    staleness_hours: int = OBJECTIVE_STALE_HOURS,
    objective: str = "rto",
) -> dict:
    """Objective evaluation with staleness and tier-default flags."""
    evaluator = evaluate_rto if objective == "rto" else evaluate_rpo
    base = evaluator(achieved_minutes, target_minutes)
    data_gaps = list(base["data_gaps"])
    measurement_stale = False
    if measured_at is not None and now is not None:
        age_hours = (_as_utc(now) - _as_utc(measured_at)).total_seconds() / 3600.0
        if age_hours > staleness_hours:
            measurement_stale = True
            data_gaps.append("measurement_stale")
    if tier_default_target:
        data_gaps.append("tier_default_target")
    confirmed = (
        base["status"] != "unknown" and not tier_default_target and not measurement_stale
    )
    return {
        **base,
        "measurement_stale": measurement_stale,
        "tier_default_target": bool(tier_default_target),
        "confirmed": confirmed,
        "data_gaps": sorted(set(data_gaps)),
    }


def extract_simulated_recovery(
    simulation_result: dict,
    critical_service_ids: list[str] | None = None,
    *,
    horizon_minutes: int | None = None,
) -> dict:
    """Extract simulated RTO from a ``twin.simulation.run_fault_simulation`` report."""
    recovery = simulation_result.get("recovery") or {}
    affected_ids = {
        item.get(node_key)
        for item in (
            list(simulation_result.get("affected_services", []))
            + list(recovery.get("sequence", []))
        )
        for node_key in ("node_id",)
        if item.get(node_key)
    }
    critical_ids = set(critical_service_ids or [])
    critical_affected = sorted(
        node_id for node_id in affected_ids if not critical_ids or node_id in critical_ids
    )
    resolve_minutes = recovery.get("time_to_resolve_minutes")
    if simulation_result.get("recovered") is False or resolve_minutes is None:
        return {
            "simulated_rto_minutes": None,
            "outcome": "failed",
            "reason": "did_not_recover_within_horizon",
            "critical_services_affected": critical_affected,
            "horizon_minutes": horizon_minutes,
            "data_gaps": ["recovery_not_observed"],
        }
    if horizon_minutes is not None and float(resolve_minutes) > float(horizon_minutes):
        return {
            "simulated_rto_minutes": None,
            "outcome": "failed",
            "reason": "did_not_recover_within_horizon",
            "critical_services_affected": critical_affected,
            "horizon_minutes": horizon_minutes,
            "data_gaps": ["recovery_not_observed"],
        }
    if not critical_affected:
        achieved = 0.0
    elif critical_ids:
        recovery_times = [
            float(item.get("expected_recovery_minute", resolve_minutes))
            for item in recovery.get("sequence", [])
            if item.get("node_id") in critical_ids
        ]
        achieved = _round1(max(recovery_times)) if recovery_times else _round1(
            float(resolve_minutes)
        )
    else:
        achieved = _round1(float(resolve_minutes))
    return {
        "simulated_rto_minutes": achieved,
        "outcome": "passed",
        "reason": None,
        "critical_services_affected": critical_affected,
        "horizon_minutes": horizon_minutes,
        "data_gaps": [],
    }


def next_drill_due(
    last_drill_at: datetime | None,
    *,
    drill_cadence_days: int = DEFAULT_DRILL_CADENCE_DAYS,
    now: datetime | None = None,
) -> datetime | None:
    if last_drill_at is None:
        return None
    return _as_utc(last_drill_at) + timedelta(days=int(drill_cadence_days))


def _pick_time(record: dict, keys: tuple[str, ...]) -> datetime | None:
    for key in keys:
        value = record.get(key)
        if isinstance(value, datetime):
            return _as_utc(value)
    return None


def latest_measurement(
    profile: dict | None = None,
    drills: list[dict] | None = None,
    restore_validations: list[dict] | None = None,
    executions: list[dict] | None = None,
) -> dict | None:
    """Newest completed measurement by measured_at, then source priority, then record id."""
    completed_statuses = {"completed", "passed", "failed", "inconclusive", "met", "missed"}
    candidates: list[tuple[datetime, int, str, dict]] = []

    def add(source: str, priority: int, record: dict, time_keys: tuple[str, ...]) -> None:
        status = record.get("status") or record.get("verdict") or record.get("outcome")
        if status is not None and str(status).lower() not in completed_statuses:
            return
        measured = _pick_time(record, time_keys)
        if measured is None:
            return
        candidates.append(
            (
                measured,
                priority,
                str(record.get("id") or ""),
                {
                    "source": source,
                    "measured_at": measured,
                    "id": record.get("id"),
                    "record": record,
                },
            )
        )

    for drill in drills or []:
        add("drill", 3, drill, ("completed_at", "measured_at", "started_at"))
    for validation in restore_validations or []:
        add(
            "restore_validation",
            2,
            validation,
            ("completed_at", "performed_at", "created_at"),
        )
    for execution in executions or []:
        add("recovery_execution", 1, execution, ("completed_at", "started_at"))
    if not candidates:
        return None
    measured, _priority, _record_id, payload = max(
        candidates, key=lambda item: (item[0], item[1], item[2])
    )
    return {**payload, "measured_at": measured}


def compliance(target: int | float | None, achieved: int | float | None) -> dict:
    if target is None or achieved is None:
        return {
            "status": "unknown",
            "objective_met": None,
            "target_minutes": target,
            "achieved_minutes": achieved,
            "gap_minutes": None,
        }
    gap = _round1(float(achieved) - float(target))
    met = float(achieved) <= float(target)
    return {
        "status": "met" if met else "missed",
        "objective_met": met,
        "target_minutes": target,
        "achieved_minutes": achieved,
        "gap_minutes": gap,
    }


def stale(
    measured_at: datetime | None, now: datetime, threshold_minutes: int
) -> bool:
    if measured_at is None:
        return True
    age_minutes = (_as_utc(now) - _as_utc(measured_at)).total_seconds() / 60.0
    return age_minutes > float(threshold_minutes)


def trend(measurements: list[dict]) -> list[dict]:
    points = [
        {
            "measured_at": _as_utc(item["measured_at"]),
            "value": item.get("value"),
            "source": item.get("source"),
            "id": item.get("id"),
        }
        for item in measurements or []
        if isinstance(item.get("measured_at"), datetime)
    ]
    points.sort(key=lambda point: (point["measured_at"], str(point.get("id") or "")))
    return points
