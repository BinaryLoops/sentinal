"""Explicit rollback contracts and independently verified rollback."""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError
from app.execution import adapters
from app.execution.common import (
    as_utc,
    audit,
    escalate_incident,
    incident_event,
    load_run,
    log_event,
    utcnow,
)
from app.execution.verification import collect_state
from app.models.enums import (
    ExecutionRunStatus,
    ExecutionStepStatus,
    IncidentEventType,
    RollbackStatus,
)
from app.models.execution import ExecutionRun, ExecutionStep
from app.models.incident import Incident
from app.models.user import User
from app.security.permissions import Permission, has_permission

ACTIVE_STATUSES = (
    ExecutionRunStatus.pending,
    ExecutionRunStatus.validating,
    ExecutionRunStatus.authorized,
    ExecutionRunStatus.executing,
    ExecutionRunStatus.verifying,
    ExecutionRunStatus.rolling_back,
)

OP_TO_ACTION_TYPE = {
    "restart": "restart_service",
    "scale": "scale_service",
    "restore_config": "restore_config",
    "flush_cache": "clear_temp_cache",
    "rotate": "rotate_service",
    "apply_config": "apply_config_change",
    "restart_container": "restart_container",
}

TRANSIENT_STATE_KEYS = {
    "restart_count",
    "restart_generation",
    "uptime",
    "uptime_seconds",
    "started_at",
    "started",
    "finished_at",
    "pid",
    "last_restart",
    "captured_at",
    "available",
    "supported",
    "state_path",
    "error",
    "observed",
    "simulated",
    "container",
    "generation",
    "instance_id",
    "last_rotation",
    "procedure",
    "cache_entries",
    "cache_flushed",
    "caches",
    "last_change",
    "applied_changes",
}


def _cannot_rollback(action_type: str) -> tuple[bool, str, str | None, str | None]:
    """Return (available, reason, rollback_operation, parameters_source)."""
    if action_type in ("restart_service", "restart_container"):
        return (
            True,
            "Re-running the same restart is idempotent and returns the target to a freshly started state.",
            "restart_container" if action_type == "restart_container" else "restart",
            "fixed",
        )
    if action_type == "scale_service":
        return (
            True,
            "Scale back to the replica count observed in pre-action state.",
            "scale",
            "pre_state.replicas",
        )
    if action_type in ("restore_config", "apply_config_change"):
        return (
            True,
            "Restore the configuration version observed in pre-action state.",
            "restore_config",
            "pre_state.config_version",
        )
    if action_type == "clear_temp_cache":
        return (
            False,
            "Clearing a temporary cache is not reversible; the cache repopulates on demand.",
            None,
            None,
        )
    if action_type == "rotate_service":
        return (
            False,
            "Service rotation has no safe automated rollback; previous credentials are revoked on rotation.",
            None,
            None,
        )
    return (False, "No rollback contract is defined for this action type.", None, None)


def define_contract(steps: list[ExecutionStep]) -> dict[str, Any]:
    """Define the explicit rollback contract before any action executes."""
    contract_steps = []
    for step in sorted(steps, key=lambda s: s.sequence):
        available, reason, operation, source = _cannot_rollback(step.action_type)
        contract_steps.append(
            {
                "sequence": step.sequence,
                "action_type": step.action_type,
                "target": step.target,
                "rollback_operation": operation,
                "rollback_available": available,
                "rollback_parameters": None,
                "parameters_source": source,
                "reason": reason,
                "idempotency_key": step.rollback_idempotency_key,
            }
        )
    return {
        "contract_version": 1,
        "defined_before_execution": True,
        "defined_at": utcnow().isoformat(),
        "steps": contract_steps,
        "available_steps": sum(1 for s in contract_steps if s["rollback_available"]),
        "materialized": False,
    }


def materialize_contract(run: ExecutionRun, pre_state: dict[str, Any]) -> dict[str, Any]:
    """Fill concrete rollback parameters from pre-action state (before execution starts)."""
    contract = dict(run.rollback_contract or define_contract(list(run.steps)))
    pre_targets = pre_state.get("targets") or {}
    contract_steps = []
    for step in sorted(run.steps, key=lambda s: s.sequence):
        target = step.target or {}
        key = f"{target.get('kind') or 'unknown'}:{target.get('id') or target.get('name') or 'unknown'}"
        pre_target = pre_targets.get(key) or {}
        state = pre_target.get("state") or {}
        available, reason, operation, source = _cannot_rollback(step.action_type)
        params: dict[str, Any] | None = {}
        if not available:
            params = None
        elif source == "pre_state.replicas":
            if pre_target.get("observed") and isinstance(state.get("replicas"), (int, float)):
                params = {"replicas": int(state["replicas"])}
            else:
                available = False
                params = None
                reason = "Pre-action replica count was not observable, so a safe scale rollback cannot be defined."
        elif source == "pre_state.config_version":
            if pre_target.get("observed") and state.get("config_version") is not None:
                params = {"config_version": str(state["config_version"])}
            else:
                available = False
                params = None
                reason = "Pre-action configuration version was not observable, so a safe restore cannot be defined."
        step.rollback_operation = operation
        step.rollback_available = available
        step.rollback_parameters = params
        step.rollback_reason = reason
        contract_steps.append(
            {
                "sequence": step.sequence,
                "action_type": step.action_type,
                "target": step.target,
                "rollback_operation": operation,
                "rollback_available": available,
                "rollback_parameters": params,
                "parameters_source": source,
                "reason": reason,
                "idempotency_key": step.rollback_idempotency_key,
            }
        )
    contract["steps"] = contract_steps
    contract["available_steps"] = sum(1 for s in contract_steps if s["rollback_available"])
    contract["materialized"] = True
    contract["materialized_at"] = utcnow().isoformat()
    run.rollback_contract = contract
    return contract


def _binding_for_step(db: Session, step: ExecutionStep) -> adapters.InfrastructureBinding | None:
    if step.adapter == "simulated":
        return None
    action_type = OP_TO_ACTION_TYPE.get(step.rollback_operation or "")
    if action_type is None:
        return None
    target = step.target or {}
    return adapters.resolve_binding(db, action_type, target.get("kind") or "", target.get("id"), strict=True)


def _comparable(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return value


def verify_rollback(pre_state: dict[str, Any], post_state: dict[str, Any]) -> dict[str, Any]:
    """Independently compare fresh post-rollback state with the captured pre-action state."""
    pre_targets = pre_state.get("targets") or {}
    post_targets = post_state.get("targets") or {}
    checks = []
    all_ok = True
    for key, pre_target in pre_targets.items():
        post_target = post_targets.get(key) or {}
        mismatches: list[str] = []
        notes: list[str] = []
        observed = bool(pre_target.get("observed"))
        if not observed:
            status = post_target.get("service_status")
            ok = status != "down"
            notes.append(f"simulated target; service registry status '{status}'")
        else:
            health = post_target.get("health") or {}
            pre_state_data = pre_target.get("state") or {}
            post_state_data = post_target.get("state") or {}
            ok = bool(health.get("healthy")) or str(post_state_data.get("status", "")).lower() in (
                "healthy",
                "running",
                "ok",
                "up",
                "ready",
            )
            if not ok:
                mismatches.append(f"not healthy after rollback ({health.get('status') or health.get('error') or 'unknown'})")
            if post_state_data.get("available") is False:
                ok = False
                mismatches.append(f"state unavailable: {post_state_data.get('error')}")
            elif post_state_data.get("supported") is False:
                notes.append("adapter does not expose state; rollback confirmed by health probe")
            else:
                keys = [
                    k
                    for k in pre_state_data.keys()
                    if k not in TRANSIENT_STATE_KEYS and k in post_state_data
                ]
                for field in keys:
                    before = _comparable(pre_state_data.get(field))
                    after = _comparable(post_state_data.get(field))
                    if before != after:
                        ok = False
                        mismatches.append(f"{field}: {before} != {after}")
                if not keys:
                    notes.append("no persistent state fields to compare; rollback confirmed by health probe")
        if not ok:
            all_ok = False
        checks.append(
            {
                "target": key,
                "passed": ok,
                "mismatches": mismatches,
                "detail": "; ".join(mismatches) if mismatches else ("; ".join(notes) or "state matches pre-action state"),
            }
        )
    return {
        "passed": all_ok,
        "checks": checks,
        "summary": "Post-rollback state matches pre-action state and targets are healthy."
        if all_ok
        else "Rollback verification failed: post-rollback state does not match pre-action state.",
        "verified_at": utcnow().isoformat(),
    }


ROLLBACK_LEASE_SECONDS = 60


def _rollback_lease_held(run: ExecutionRun, worker: str, generation: int) -> bool:
    return run.lease_owner == worker and int(run.lease_generation or 0) == generation


def request_rollback(
    db: Session,
    run_id: uuid.UUID,
    actor: User,
    *,
    note: str | None = None,
    worker: str = "rollback",
) -> ExecutionRun:
    run = load_run(db, run_id, lock=True)
    if not has_permission(actor, Permission.EXECUTION_OPERATE):
        db.rollback()
        raise ForbiddenError("Only administrators and operators can request rollback.")
    if run.status == ExecutionRunStatus.rolled_back and run.rollback_status == RollbackStatus.completed:
        db.rollback()
        return run
    if run.rollback_status == RollbackStatus.completed:
        db.rollback()
        return run
    if run.status in ACTIVE_STATUSES:
        db.rollback()
        raise ConflictError("Execution is still in progress; cancel it before requesting rollback.")
    now = utcnow()
    resuming = run.rollback_status == RollbackStatus.running
    if resuming and run.lease_expires_at is not None and as_utc(run.lease_expires_at) > now:
        db.rollback()
        raise ConflictError(f"Rollback is already in progress for execution {run.reference}.")
    available_steps = [
        step
        for step in run.steps
        if step.rollback_available
        and step.adapter != "simulated"
        and step.status
        in (ExecutionStepStatus.succeeded, ExecutionStepStatus.failed, ExecutionStepStatus.timed_out, ExecutionStepStatus.executing)
        and step.rollback_status != "completed"
    ]
    if not available_steps and not resuming:
        db.rollback()
        raise ConflictError(
            "No safe automated rollback is available for this execution. Follow the action's manual rollback guidance."
        )
    generation = int(run.lease_generation or 0) + 1
    run.lease_owner = worker
    run.lease_generation = generation
    run.lease_expires_at = now + timedelta(seconds=ROLLBACK_LEASE_SECONDS)
    run.rollback_status = RollbackStatus.running
    run.rollback_requested_by = actor.id
    run.rollback_requested_by_email = actor.email
    run.rollback_started_at = now
    run.rollback_result = {"note": note, "requested_by": actor.email, "started_at": now.isoformat()}
    log_event(db, run, "info", "rolling_back", f"Rollback requested by {actor.email}.", {"note": note})
    audit(db, actor, "execution.rollback_started", run, details={"reference": run.reference, "note": note})
    incident_event(
        db,
        run.incident_id,
        IncidentEventType.execution_failed,
        f"Rollback started for execution {run.reference}.",
        actor=actor,
        metadata={"run_id": str(run.id), "reference": run.reference, "note": note},
    )
    db.commit()

    step_results: list[dict[str, Any]] = []
    step_ids = [step.id for step in sorted(run.steps, key=lambda s: s.sequence, reverse=True)]
    for step_id in step_ids:
        run = load_run(db, run_id, lock=True)
        if not _rollback_lease_held(run, worker, generation):
            db.rollback()
            return load_run(db, run_id)
        step = next((s for s in run.steps if s.id == step_id), None)
        if step is None:
            db.rollback()
            continue
        attempted = step.started_at is not None or step.attempts > 0
        if not step.rollback_available:
            log_event(
                db,
                run,
                "info",
                "rolling_back",
                f"Step #{step.sequence} ({step.action_type}) has no automated rollback: {step.rollback_reason}",
                {"sequence": step.sequence},
            )
            step_results.append({"sequence": step.sequence, "status": "not_available", "reason": step.rollback_reason})
            db.commit()
            continue
        if not attempted:
            step_results.append({"sequence": step.sequence, "status": "skipped_not_executed"})
            db.rollback()
            continue
        if step.rollback_status == "completed":
            step_results.append({"sequence": step.sequence, "status": "completed", "idempotent_replay": True})
            db.rollback()
            continue
        sequence = step.sequence
        binding = None
        binding_error: adapters.AdapterError | None = None
        try:
            binding = _binding_for_step(db, step)
        except adapters.AdapterError as exc:
            binding_error = exc
        action_type = OP_TO_ACTION_TYPE.get(step.rollback_operation or "", step.action_type)
        target = dict(step.target or {})
        parameters = dict(step.rollback_parameters or {})
        idempotency_key = step.rollback_idempotency_key
        step.rollback_status = "running"
        step.rollback_attempts = (step.rollback_attempts or 0) + 1
        run.lease_owner = worker
        run.lease_generation = generation
        run.lease_expires_at = utcnow() + timedelta(seconds=ROLLBACK_LEASE_SECONDS)
        db.commit()
        if binding_error is not None:
            outcome: tuple[str, Any] = ("error", binding_error)
        else:
            try:
                result = adapters.execute(binding, action_type, target, parameters, idempotency_key)
                outcome = ("ok", result)
            except adapters.AdapterError as exc:
                outcome = ("error", exc)

        run = load_run(db, run_id, lock=True)
        if not _rollback_lease_held(run, worker, generation):
            db.rollback()
            return load_run(db, run_id)
        step = next((s for s in run.steps if s.id == step_id), None)
        if step is None:
            db.rollback()
            continue
        if outcome[0] == "ok":
            result = outcome[1]
            step.rollback_status = "completed"
            step.rollback_result = result.as_dict()
            step.rollback_finished_at = utcnow()
            log_event(
                db,
                run,
                "info",
                "rolling_back",
                f"Rollback of step #{sequence} ({step.action_type}) completed: {result.message}",
                {"sequence": sequence, "result": step.rollback_result},
            )
            audit(
                db,
                actor,
                "execution.rollback_step_succeeded",
                run,
                details={"sequence": sequence, "operation": step.rollback_operation, "result": step.rollback_result},
            )
            step_results.append({"sequence": sequence, "status": "completed"})
        else:
            exc = outcome[1]
            step.rollback_status = "failed"
            step.rollback_result = {"ok": False, "error": exc.message, "status_code": exc.status_code}
            step.rollback_finished_at = utcnow()
            log_event(
                db,
                run,
                "error",
                "rolling_back",
                f"Rollback of step #{sequence} ({step.action_type}) failed: {exc.message}",
                {"sequence": sequence, "error": exc.message},
            )
            audit(
                db,
                actor,
                "execution.rollback_step_failed",
                run,
                details={"sequence": sequence, "error": exc.message},
            )
            step_results.append({"sequence": sequence, "status": "failed", "error": exc.message})
        db.commit()

    post_state = collect_state(db, run, phase="post_rollback")
    verification = verify_rollback(run.pre_state or {}, post_state)
    steps_ok = all(r["status"] in ("completed", "not_available", "skipped_not_executed") for r in step_results)
    verified = bool(steps_ok and verification["passed"])
    run = load_run(db, run_id, lock=True)
    if not _rollback_lease_held(run, worker, generation):
        db.rollback()
        return load_run(db, run_id)
    finished = utcnow()
    run.rollback_finished_at = finished
    run.rollback_result = {
        "note": note,
        "requested_by": actor.email,
        "started_at": as_utc(run.rollback_started_at).isoformat() if run.rollback_started_at else None,
        "finished_at": finished.isoformat(),
        "verified": verified,
        "steps": step_results,
        "verification": verification,
        "post_state": post_state,
        "summary": (
            f"Rollback completed and independently verified: {verification['summary']}"
            if verified
            else f"Rollback failed: {verification['summary']}"
        ),
    }
    incident = db.get(Incident, run.incident_id)
    if verified:
        run.rollback_status = RollbackStatus.completed
        run.status = ExecutionRunStatus.rolled_back
        run.finished_at = run.finished_at or finished
        run.stage_message = "Rollback completed and verified."
        log_event(db, run, "info", "rolled_back", run.rollback_result["summary"])
        audit(db, actor, "execution.rollback_completed", run, details={"reference": run.reference, "verified": True})
        incident_event(
            db,
            run.incident_id,
            IncidentEventType.remediation_rolled_back,
            f"Execution {run.reference} rolled back and verified; targets match pre-action state.",
            actor=actor,
            metadata={"run_id": str(run.id), "reference": run.reference, "verified": True},
        )
    else:
        run.rollback_status = RollbackStatus.failed
        run.stage_message = "Rollback failed verification."
        log_event(db, run, "error", "rolling_back", run.rollback_result["summary"])
        audit(db, actor, "execution.rollback_failed", run, details={"reference": run.reference, "verified": False})
        if incident is not None:
            escalate_incident(
                db,
                incident,
                reason=f"rollback of execution {run.reference} failed; manual remediation required",
                actor=actor,
                run=run,
            )
    db.commit()
    return load_run(db, run_id)
