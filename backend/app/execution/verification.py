"""Post-action verification: fresh telemetry and state, compared to pre-action state."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.execution import adapters
from app.models.alert import Alert
from app.models.enums import AlertSeverity, AlertStatus, VerificationStatus
from app.models.execution import ExecutionRun, ExecutionStep
from app.models.monitoring import TelemetrySample
from app.models.service import Service

REGRESSION_METRIC_RE = re.compile(
    r"(error|fail|latency|response_time|duration|timeout|5xx|4xx|restart|unavailable)", re.IGNORECASE
)
METRIC_TOLERANCE_RATIO = 1.25
METRIC_TOLERANCE_ABS = 0.05
HEALTHY_STATES = {"healthy", "running", "ok", "up", "ready"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _target_key(step: ExecutionStep) -> str:
    target = step.target or {}
    return f"{target.get('kind') or 'unknown'}:{target.get('id') or target.get('name') or 'unknown'}"


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (ValueError, AttributeError):
        return None


def _obs_key(target: dict[str, Any]) -> str:
    return f"{target.get('kind') or 'unknown'}:{target.get('id') or target.get('name') or 'unknown'}"


def collect_state(db: Session, run: ExecutionRun, *, phase: str, since: datetime | None = None) -> dict[str, Any]:
    """Capture live adapter state, health and telemetry for every target of a run."""
    now = utcnow()
    targets: dict[str, dict[str, Any]] = {}
    service_ids: set[uuid.UUID] = set()
    for step in run.steps:
        target = step.target or {}
        key = _target_key(step)
        if key in targets:
            continue
        try:
            binding = adapters.resolve_binding(db, step.action_type, target.get("kind") or "", target.get("id"), strict=False)
        except adapters.AdapterError:
            binding = None
        state = adapters.read_state(binding, {"id": target.get("id")}) if binding else {"simulated": True, "observed": False}
        health = adapters.health_check(binding) if binding else {"checked": False, "healthy": None, "simulated": True}
        service_row: Service | None = None
        svc_uuid = _as_uuid(target.get("id")) if target.get("kind") == "service" else None
        if svc_uuid is not None:
            service_row = db.get(Service, svc_uuid)
            if service_row is not None:
                service_ids.add(service_row.id)
        targets[key] = {
            "kind": target.get("kind"),
            "id": target.get("id"),
            "name": target.get("name"),
            "service_id": str(service_row.id) if service_row else None,
            "service_status": service_row.status.value if service_row else None,
            "service_name": service_row.name if service_row else None,
            "adapter": binding.adapter_type.value if binding else "simulated",
            "binding_name": binding.name if binding else None,
            "state": state,
            "health": health,
            "observed": binding is not None,
        }
    window_start = since or (run.started_at - timedelta(minutes=5) if run.started_at else now - timedelta(minutes=5))
    if window_start > now:
        window_start = now - timedelta(minutes=5)
    telemetry_targets = [
        svc.telemetry_target_id
        for svc in (db.get(Service, sid) for sid in service_ids)
        if svc is not None and svc.telemetry_target_id is not None
    ]
    telemetry_metrics: dict[str, dict[str, Any]] = {}
    if telemetry_targets:
        samples = list(
            db.scalars(
                select(TelemetrySample).where(
                    TelemetrySample.target_id.in_(telemetry_targets),
                    TelemetrySample.collected_at >= window_start,
                    TelemetrySample.collected_at <= now,
                )
            )
        )
        grouped: dict[str, list[float]] = {}
        for sample in samples:
            grouped.setdefault(sample.metric, []).append(float(sample.value))
        for metric, values in grouped.items():
            telemetry_metrics[metric] = {
                "mean": round(sum(values) / len(values), 4),
                "min": round(min(values), 4),
                "max": round(max(values), 4),
                "count": len(values),
            }
    alerts_out: dict[str, Any] = {"active": [], "new_active_high_critical": 0, "resolved_count": 0}
    if service_ids:
        alerts = list(
            db.scalars(
                select(Alert).where(Alert.service_id.in_(service_ids)).order_by(Alert.first_seen_at.desc()).limit(200)
            )
        )
        run_started = run.started_at or now
        active = 0
        new_high = 0
        resolved = 0
        for alert in alerts:
            first_seen = alert.first_seen_at
            if first_seen is not None and first_seen.tzinfo is None:
                first_seen = first_seen.replace(tzinfo=timezone.utc)
            entry = {
                "id": str(alert.id),
                "title": alert.title,
                "severity": alert.severity.value,
                "status": alert.status.value,
                "first_seen_at": _iso(first_seen),
            }
            if alert.status in (AlertStatus.open, AlertStatus.acknowledged):
                active += 1
                if len(alerts_out["active"]) < 25:
                    alerts_out["active"].append(entry)
                if first_seen is not None and first_seen >= run_started and alert.severity in (
                    AlertSeverity.critical,
                    AlertSeverity.high,
                ):
                    new_high += 1
            elif alert.resolved_at is not None:
                resolved_at = alert.resolved_at
                if resolved_at.tzinfo is None:
                    resolved_at = resolved_at.replace(tzinfo=timezone.utc)
                if resolved_at >= window_start:
                    resolved += 1
        alerts_out["active_count"] = active
        alerts_out["new_active_high_critical"] = new_high
        alerts_out["resolved_count"] = resolved
    return {
        "captured_at": _iso(now),
        "phase": phase,
        "targets": targets,
        "telemetry": {"window_start": _iso(window_start), "window_end": _iso(now), "metrics": telemetry_metrics},
        "alerts": alerts_out,
    }


def _state_healthy(target: dict[str, Any]) -> tuple[bool, str]:
    if not target.get("observed"):
        status = target.get("service_status")
        if status == "down":
            return False, "SENTINEL service registry reports the service as down"
        return True, f"service registry status '{status or 'unknown'}' (simulated adapter: no live infrastructure)"
    health = target.get("health") or {}
    if health.get("healthy") is True:
        return True, f"health check passed ({health.get('status', 'healthy')})"
    state = target.get("state") or {}
    if state.get("available") is True and str(state.get("status", "")).lower() in HEALTHY_STATES:
        return True, f"adapter state reports '{state.get('status')}'"
    return False, f"health check failed ({health.get('status') or health.get('error') or 'not healthy'})"


def _outcome_for_step(step: ExecutionStep, post_target: dict[str, Any], pre_target: dict[str, Any] | None) -> tuple[bool, str]:
    if not post_target or not post_target.get("observed"):
        if (post_target or {}).get("adapter") == "simulated" or step.adapter == "simulated":
            return True, "Simulated execution: no live infrastructure state exists to confirm the outcome."
        return False, "No observable target state to confirm the expected outcome."
    state = post_target.get("state") or {}
    if state.get("available") is False:
        return False, f"Adapter state unavailable: {state.get('error') or 'unknown error'}"
    if state.get("supported") is False:
        return True, "Adapter does not expose state; expected outcome inferred from adapter response and health."
    params = step.parameters or {}
    pre_state = (pre_target or {}).get("state") or {}
    at = step.action_type
    if at == "scale_service":
        if "replicas" not in state:
            return True, "Adapter does not report replica count; expected outcome not directly observable."
        wanted = int(params.get("replicas"))
        ok = int(state.get("replicas")) == wanted
        return ok, f"replicas={state.get('replicas')} (expected {wanted})"
    if at == "restore_config":
        wanted = str(params.get("config_version"))
        ok = str(state.get("config_version")) == wanted
        return ok, f"config_version={state.get('config_version')} (expected {wanted})"
    if at == "apply_config_change":
        change_key = str(params.get("change_key"))
        if params.get("config_version") is not None:
            wanted = str(params.get("config_version"))
            ok = str(state.get("config_version")) == wanted
            return ok, f"config_version={state.get('config_version')} (expected {wanted})"
        applied = state.get("applied_changes")
        if isinstance(applied, list):
            ok = change_key in [str(x) for x in applied]
            return ok, f"applied_changes includes '{change_key}': {ok}"
        if state.get("last_change") == change_key:
            return True, f"last_change='{change_key}'"
        changed = state.get("config_version") != pre_state.get("config_version")
        return changed, f"config_version changed {pre_state.get('config_version')} -> {state.get('config_version')}"
    if at == "clear_temp_cache":
        cache_name = str(params.get("cache_name"))
        if state.get("cache_flushed") is True:
            return True, "adapter reports cache flushed"
        caches = state.get("caches")
        if isinstance(caches, dict) and cache_name in caches:
            ok = int(caches.get(cache_name) or 0) == 0
            return ok, f"cache '{cache_name}' entries={caches.get(cache_name)}"
        if "cache_entries" in state:
            ok = int(state.get("cache_entries") or 0) == 0
            return ok, f"cache_entries={state.get('cache_entries')}"
        return True, "Adapter does not report cache sizes; expected outcome not directly observable."
    if at == "rotate_service":
        procedure = str(params.get("procedure"))
        if state.get("procedure") == procedure or state.get("last_rotation") == procedure:
            return True, f"rotation procedure '{procedure}' observed"
        if "generation" in state and "generation" in pre_state:
            ok = state.get("generation") != pre_state.get("generation")
            return ok, f"generation {pre_state.get('generation')} -> {state.get('generation')}"
        if "instance_id" in state and "instance_id" in pre_state:
            ok = state.get("instance_id") != pre_state.get("instance_id")
            return ok, f"instance_id changed: {ok}"
        return True, f"Adapter does not report rotation state for procedure '{procedure}'."
    if at == "restart_service":
        if "restart_generation" in state and "restart_generation" in pre_state:
            ok = int(state.get("restart_generation") or 0) > int(pre_state.get("restart_generation") or 0)
            return ok, f"restart_generation {pre_state.get('restart_generation')} -> {state.get('restart_generation')}"
        healthy = str(state.get("status", "")).lower() in HEALTHY_STATES
        return healthy, f"status={state.get('status')}"
    if at == "restart_container":
        if state.get("running") is True:
            prev = int(pre_state.get("restart_count") or 0)
            now_count = int(state.get("restart_count") or 0)
            if "restart_count" in state and now_count > prev:
                return True, f"container running, restart_count {prev} -> {now_count}"
            return True, "container is running after restart"
        return False, f"container not running (status={state.get('status')})"
    return True, "No specific postcondition defined for this action type."


def evaluate(run: ExecutionRun, pre_state: dict[str, Any], post_state: dict[str, Any]) -> dict[str, Any]:
    pre_targets = pre_state.get("targets") or {}
    post_targets = post_state.get("targets") or {}
    criteria: list[dict[str, Any]] = []

    availability_ok = True
    availability_details: list[dict[str, Any]] = []
    for key, post_target in post_targets.items():
        ok, detail = _state_healthy(post_target)
        if not ok:
            pre_target = pre_targets.get(key)
            if pre_target is not None and not pre_target.get("observed") and post_target.get("observed"):
                detail = detail
            availability_ok = False
        availability_details.append({"target": key, "healthy": ok, "detail": detail})
    criteria.append(
        {
            "name": "service_available",
            "description": "Every target is healthy after the action (live health probe or service registry).",
            "passed": availability_ok,
            "detail": "; ".join(f"{d['target']}: {d['detail']}" for d in availability_details) or "No targets.",
        }
    )

    outcome_details: list[dict[str, Any]] = []
    outcome_ok = True
    executed = [s for s in run.steps if s.status.value == "succeeded"]
    for step in executed:
        key = _target_key(step)
        ok, detail = _outcome_for_step(step, post_targets.get(key) or {}, pre_targets.get(key))
        if not ok:
            outcome_ok = False
        outcome_details.append(
            {"sequence": step.sequence, "action_type": step.action_type, "target": key, "confirmed": ok, "detail": detail}
        )
    if not executed:
        outcome_ok = False
        outcome_details.append({"detail": "No step succeeded; expected outcome cannot be confirmed."})
    criteria.append(
        {
            "name": "expected_outcome",
            "description": "Post-action state matches the expected outcome of each executed step.",
            "passed": outcome_ok,
            "detail": "; ".join(f"#{d.get('sequence', '-')} {d.get('action_type', '')}: {d.get('detail')}" for d in outcome_details),
        }
    )

    pre_metrics = ((pre_state.get("telemetry") or {}).get("metrics")) or {}
    post_metrics = ((post_state.get("telemetry") or {}).get("metrics")) or {}
    metric_checks: list[dict[str, Any]] = []
    metrics_ok = True
    metrics_regressed = False
    for metric, post in post_metrics.items():
        if not REGRESSION_METRIC_RE.search(metric):
            continue
        pre = pre_metrics.get(metric)
        if not pre or not pre.get("count") or not post.get("count"):
            continue
        pre_mean = float(pre.get("mean", 0.0))
        post_mean = float(post.get("mean", 0.0))
        threshold = pre_mean * METRIC_TOLERANCE_RATIO + METRIC_TOLERANCE_ABS
        ok = post_mean <= threshold
        if not ok:
            metrics_ok = False
            metrics_regressed = True
        metric_checks.append(
            {
                "metric": metric,
                "pre_mean": pre_mean,
                "post_mean": post_mean,
                "threshold": round(threshold, 4),
                "passed": ok,
            }
        )
    metrics_detail = (
        "; ".join(f"{m['metric']}: {m['pre_mean']} -> {m['post_mean']} (limit {m['threshold']})" for m in metric_checks)
        if metric_checks
        else "No comparable error/latency telemetry samples before and after the action."
    )
    criteria.append(
        {
            "name": "metrics_stable",
            "description": "Error and latency telemetry after the action does not regress beyond tolerance.",
            "passed": metrics_ok,
            "detail": metrics_detail,
        }
    )

    alerts = post_state.get("alerts") or {}
    new_high = int(alerts.get("new_active_high_critical") or 0)
    alerts_ok = new_high == 0
    criteria.append(
        {
            "name": "alerts_not_worse",
            "description": "No new high or critical alerts were raised for the service after the action started.",
            "passed": alerts_ok,
            "detail": f"new active high/critical alerts: {new_high}; active alerts: {alerts.get('active_count', len(alerts.get('active') or []))}",
        }
    )

    regression_detected = bool(metrics_regressed or (not alerts_ok) or (not availability_ok))
    criteria.append(
        {
            "name": "no_regression",
            "description": "No regression detected in availability, telemetry or alerts compared with the pre-action state.",
            "passed": not regression_detected,
            "detail": (
                "Regression detected: " + ", ".join(
                    name
                    for name, bad in (
                        ("availability", not availability_ok),
                        ("metrics", metrics_regressed),
                        ("alerts", not alerts_ok),
                    )
                    if bad
                )
            )
            if regression_detected
            else "No regression detected.",
        }
    )

    all_passed = all(c["passed"] for c in criteria)
    outcome_confirmed = bool(outcome_ok and availability_ok)
    if all_passed:
        status = VerificationStatus.passed
    elif regression_detected and outcome_ok and availability_ok:
        status = VerificationStatus.regressed
    else:
        status = VerificationStatus.failed
    failed_names = [c["name"] for c in criteria if not c["passed"]]
    summary = (
        "Verification passed: availability, expected outcome, telemetry and alerts are within criteria."
        if all_passed
        else f"Verification {status.value}: failed criteria: {', '.join(failed_names)}."
    )
    return {
        "status": status.value,
        "criteria": criteria,
        "outcome_confirmed": outcome_confirmed,
        "regression_detected": regression_detected,
        "availability": {"ok": availability_ok, "targets": availability_details},
        "metrics": {"ok": metrics_ok, "checks": metric_checks},
        "alerts": {"ok": alerts_ok, "new_active_high_critical": new_high, "active_count": alerts.get("active_count", 0)},
        "outcome": {"confirmed": outcome_ok, "steps": outcome_details},
        "summary": summary,
    }
