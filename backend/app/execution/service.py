"""Controlled execution gateway: approval checks, locking, state machine, recovery."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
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
from app.execution.rollback import define_contract, materialize_contract
from app.execution.verification import collect_state, evaluate
from app.models.enums import (
    ExecutionRunStatus,
    ExecutionStepStatus,
    IncidentEventType,
    IncidentStatus,
    RemediationActionStatus,
    RemediationApprovalStatus,
    RemediationPlanStatus,
    RollbackStatus,
    VerificationStatus,
)
from app.models.execution import (
    ExecutionRun,
    ExecutionStep,
    ExecutionVerification,
)
from app.models.incident import Incident
from app.models.remediation import RemediationAction, RemediationPlan
from app.models.user import User
from app.remediation.catalog import validate_action
from app.remediation.digest import plan_digest
from app.remediation.planner import incident_fingerprint
from app.remediation.service import _fresh_policy_for_plan, load_plan
from app.security.permissions import Permission, has_permission

DEFAULT_TIMEOUT_SECONDS = 300
LEASE_SECONDS = 60
MAX_STEP_RETRIES = 2

TERMINAL_STATUSES = {
    ExecutionRunStatus.succeeded,
    ExecutionRunStatus.failed,
    ExecutionRunStatus.rolled_back,
    ExecutionRunStatus.cancelled,
    ExecutionRunStatus.timed_out,
}
ACTIVE_STATUSES = {
    ExecutionRunStatus.pending,
    ExecutionRunStatus.validating,
    ExecutionRunStatus.authorized,
    ExecutionRunStatus.executing,
    ExecutionRunStatus.verifying,
}
NOT_EXECUTABLE_PLAN_STATUSES = {
    RemediationPlanStatus.executing,
    RemediationPlanStatus.executed,
    RemediationPlanStatus.failed,
    RemediationPlanStatus.cancelled,
    RemediationPlanStatus.rejected,
    RemediationPlanStatus.expired,
    RemediationPlanStatus.superseded,
}


def _target_payload(action: RemediationAction) -> dict[str, Any]:
    return {
        "kind": action.target_kind,
        "id": action.target_id,
        "name": action.target_name,
        "environment": action.target_environment,
        "tier": action.target_tier,
    }


def _validate_action_payload(action: RemediationAction) -> dict[str, Any]:
    return {
        "action_type": action.action_type.value,
        "target_kind": action.target_kind,
        "target_id": action.target_id,
        "target_name": action.target_name,
        "target_environment": action.target_environment,
        "parameters": action.parameters or {},
    }


def _refresh_rollback_status(run: ExecutionRun) -> RollbackStatus:
    has_available = any(
        step.rollback_available
        and step.adapter != "simulated"
        and (step.started_at is not None or (step.attempts or 0) > 0)
        for step in run.steps
    )
    if run.rollback_status not in (RollbackStatus.completed, RollbackStatus.running):
        run.rollback_status = RollbackStatus.available if has_available else RollbackStatus.not_available
    return run.rollback_status


def _plan_for_run(db: Session, run: ExecutionRun) -> RemediationPlan | None:
    return load_plan(db, run.plan_id)


def _claim_lease(run: ExecutionRun, worker: str, now: datetime | None = None) -> int:
    """Take ownership of the run with a new fencing generation; the previous holder becomes stale."""
    now = now or utcnow()
    run.lease_owner = worker
    run.lease_generation = int(run.lease_generation or 0) + 1
    run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    return run.lease_generation


def _lease_held(run: ExecutionRun, worker: str, generation: int) -> bool:
    return run.lease_owner == worker and int(run.lease_generation or 0) == generation


def _cancel_reason(run: ExecutionRun, default: str) -> str:
    return run.cancel_reason or run.error_message or default


def _reject_plan(
    db: Session,
    plan: RemediationPlan,
    actor: User,
    code: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
    mutate=None,
) -> None:
    if mutate is not None:
        mutate()
    audit(
        db,
        actor,
        "execution.rejected",
        None,
        details={
            "reason": code,
            "message": message,
            "plan_id": str(plan.id),
            "reference": plan.reference,
            **(details or {}),
        },
        plan_id=plan.id,
        incident_id=plan.incident_id,
    )
    db.commit()
    raise ConflictError(message, details={"reason": code, **(details or {})})


def _plan_gate_checks(
    db: Session,
    plan: RemediationPlan,
    run_digest: str | None,
    now: datetime,
    *,
    allow_executing: bool = False,
) -> list[dict[str, Any]]:
    """Re-check every authorization precondition. Returns a list of failure dicts."""
    failures: list[dict[str, Any]] = []
    incident = db.get(Incident, plan.incident_id)
    decision = plan.policy_decision or {}
    approval = plan.approval
    status_ok = plan.status == RemediationPlanStatus.approved or (
        allow_executing and plan.status == RemediationPlanStatus.executing
    )
    if not status_ok:
        failures.append({"code": "plan_not_approved", "message": f"Plan {plan.reference} is {plan.status.value}, not approved."})
    if plan.expires_at is not None and as_utc(plan.expires_at) <= now:
        plan.status = RemediationPlanStatus.expired
        if approval is not None and approval.status in (RemediationApprovalStatus.pending, RemediationApprovalStatus.approved):
            approval.status = RemediationApprovalStatus.expired
        failures.append({"code": "plan_expired", "message": f"Plan {plan.reference} approval has expired."})
    if approval is not None:
        if approval.status != RemediationApprovalStatus.approved:
            failures.append(
                {"code": "approval_not_approved", "message": f"Plan approval is {approval.status.value}; only an approved plan may execute."}
            )
        elif approval.expires_at is not None and as_utc(approval.expires_at) <= now:
            approval.status = RemediationApprovalStatus.expired
            plan.status = RemediationPlanStatus.expired
            failures.append({"code": "approval_expired", "message": "Plan approval has expired."})
    elif decision.get("decision") != "allow":
        failures.append(
            {"code": "approval_missing", "message": "Plan has no approval record and was not policy auto-approved."}
        )
    recomputed = plan_digest(plan)
    if not plan.approved_digest:
        failures.append({"code": "approval_digest_missing", "message": "Plan has no recorded approval digest."})
    elif plan.approved_digest != recomputed or (run_digest is not None and run_digest != recomputed):
        failures.append(
            {
                "code": "plan_modified",
                "message": "Plan content changed after approval; the approval no longer applies.",
                "details": {"approved_digest": plan.approved_digest, "actual_digest": recomputed},
            }
        )
    if incident is None:
        failures.append({"code": "incident_missing", "message": "Incident for this plan no longer exists."})
    else:
        if incident.status in (IncidentStatus.resolved, IncidentStatus.closed):
            failures.append({"code": "incident_not_active", "message": f"Incident is already {incident.status.value}."})
        current = incident_fingerprint(db, incident)
        if current != plan.context_fingerprint:
            plan.status = RemediationPlanStatus.superseded
            if approval is not None and approval.status in (RemediationApprovalStatus.pending, RemediationApprovalStatus.approved):
                approval.status = RemediationApprovalStatus.superseded
            failures.append(
                {
                    "code": "plan_stale",
                    "message": "Plan is stale: the incident context changed after it was generated.",
                    "details": {"expected": plan.context_fingerprint, "actual": current},
                }
            )
    fresh = _fresh_policy_for_plan(db, plan, now)
    if fresh.get("decision") == "deny":
        failures.append(
            {
                "code": "policy_denied",
                "message": "Current policy denies this remediation plan.",
                "details": {"reasons": [r.get("message") for r in fresh.get("reasons", [])]},
            }
        )
    elif fresh.get("decision") == "require_approval" and (approval is None or approval.status != RemediationApprovalStatus.approved):
        failures.append({"code": "approval_required", "message": "Current policy requires a human approval that is not present."})
    for action in sorted(plan.actions, key=lambda a: a.sequence):
        result = validate_action(db, _validate_action_payload(action))
        if not result.get("valid"):
            failures.append(
                {
                    "code": "action_invalid",
                    "message": f"Action #{action.sequence} ({action.action_type.value}) is no longer valid: "
                    + "; ".join(str(e.get("message")) for e in result.get("errors", [])),
                    "details": {"sequence": action.sequence, "errors": result.get("errors", [])},
                }
            )
            continue
        try:
            adapters.resolve_binding(db, action.action_type.value, action.target_kind, action.target_id, strict=True)
        except adapters.AdapterError as exc:
            failures.append(
                {
                    "code": "adapter_unavailable",
                    "message": f"Action #{action.sequence} ({action.action_type.value}) cannot be executed: {exc.message}",
                    "details": {"sequence": action.sequence},
                }
            )
    return failures


def _authorization_snapshot(plan: RemediationPlan, actor: User, fresh: dict[str, Any], now: datetime) -> dict[str, Any]:
    approval = plan.approval
    return {
        "actor_id": str(actor.id),
        "actor_email": actor.email,
        "actor_role": actor.role,
        "checked_at": now.isoformat(),
        "plan_reference": plan.reference,
        "plan_status": plan.status.value,
        "plan_digest": plan.approved_digest,
        "approval": {
            "id": str(approval.id) if approval is not None else None,
            "status": approval.status.value if approval is not None else None,
            "approver_email": approval.approver_email if approval is not None else None,
            "decided_at": as_utc(approval.decided_at).isoformat() if approval is not None and approval.decided_at else None,
            "policy_auto_approved": approval is None,
        },
        "policy": {
            "decision": fresh.get("decision"),
            "policy_id": str(fresh.get("policy_id")) if fresh.get("policy_id") else None,
            "policy_name": fresh.get("policy_name"),
            "reasons": [r.get("message") for r in fresh.get("reasons", [])],
        },
        "plan_expires_at": as_utc(plan.expires_at).isoformat() if plan.expires_at else None,
    }


def create_execution_run(
    db: Session,
    plan_id: uuid.UUID,
    actor: User,
    *,
    idempotency_key: str | None = None,
    timeout_seconds: int | None = None,
) -> ExecutionRun:
    """Accept an execution request for an approved plan and run it to a terminal state."""
    if not has_permission(actor, Permission.EXECUTION_RUN):
        raise ForbiddenError("Only administrators and operators can request remediation execution.")
    if idempotency_key:
        existing = db.scalar(select(ExecutionRun).where(ExecutionRun.idempotency_key == idempotency_key))
        if existing is not None:
            if existing.plan_id != plan_id:
                raise ConflictError("Idempotency key was already used for a different remediation plan.")
            return load_run(db, existing.id)
    # Serialize concurrent requests for the same plan on the plan row.
    db.execute(select(RemediationPlan.id).where(RemediationPlan.id == plan_id).with_for_update())
    plan = load_plan(db, plan_id)
    now = utcnow()
    existing_run = db.scalar(select(ExecutionRun).where(ExecutionRun.plan_id == plan.id))
    if existing_run is not None:
        _reject_plan(
            db,
            plan,
            actor,
            "plan_already_executed",
            f"Plan {plan.reference} already has execution run {existing_run.reference}; approval cannot be replayed.",
            details={"run_id": str(existing_run.id), "run_reference": existing_run.reference},
        )
    if plan.status == RemediationPlanStatus.pending_approval:
        _reject_plan(
            db,
            plan,
            actor,
            "not_approved",
            f"Plan {plan.reference} is still awaiting approval; approval is required before execution.",
        )
    if plan.status != RemediationPlanStatus.approved:
        _reject_plan(
            db,
            plan,
            actor,
            "plan_not_executable",
            f"Plan {plan.reference} cannot be executed in status '{plan.status.value}'.",
        )
    decision = plan.policy_decision or {}
    approval = plan.approval
    if approval is not None and approval.status != RemediationApprovalStatus.approved:
        _reject_plan(
            db,
            plan,
            actor,
            "approval_not_approved",
            f"Plan {plan.reference} approval is {approval.status.value}; a rejected or expired approval cannot execute.",
        )
    if approval is None and decision.get("decision") != "allow":
        _reject_plan(db, plan, actor, "approval_missing", f"Plan {plan.reference} has no valid approval.")

    def _expire() -> None:
        plan.status = RemediationPlanStatus.expired
        if approval is not None and approval.status in (RemediationApprovalStatus.pending, RemediationApprovalStatus.approved):
            approval.status = RemediationApprovalStatus.expired

    if plan.expires_at is not None and as_utc(plan.expires_at) <= now:
        _reject_plan(
            db,
            plan,
            actor,
            "plan_expired",
            f"Plan {plan.reference} approval has expired; generate and approve a new plan.",
            mutate=_expire,
        )
    recomputed = plan_digest(plan)
    if not plan.approved_digest:
        _reject_plan(db, plan, actor, "approval_digest_missing", f"Plan {plan.reference} has no recorded approval digest.")
    if plan.approved_digest != recomputed:
        _reject_plan(
            db,
            plan,
            actor,
            "plan_modified",
            f"Plan {plan.reference} was modified after approval; the approval no longer applies.",
            details={"approved_digest": plan.approved_digest, "actual_digest": recomputed},
        )
    incident = db.get(Incident, plan.incident_id)
    if incident is None:
        _reject_plan(db, plan, actor, "incident_missing", "Incident for this plan no longer exists.")
    assert incident is not None
    if incident.status in (IncidentStatus.resolved, IncidentStatus.closed):
        _reject_plan(
            db,
            plan,
            actor,
            "incident_not_active",
            f"Incident is already {incident.status.value}; no remediation should be executed.",
        )

    def _stale() -> None:
        plan.status = RemediationPlanStatus.superseded
        if approval is not None and approval.status in (RemediationApprovalStatus.pending, RemediationApprovalStatus.approved):
            approval.status = RemediationApprovalStatus.superseded

    current_fingerprint = incident_fingerprint(db, incident)
    if current_fingerprint != plan.context_fingerprint:
        _reject_plan(
            db,
            plan,
            actor,
            "plan_stale",
            f"Plan {plan.reference} is stale: the incident context changed after the plan was generated.",
            details={"expected": plan.context_fingerprint, "actual": current_fingerprint},
            mutate=_stale,
        )
    fresh = _fresh_policy_for_plan(db, plan, now)
    if fresh.get("decision") == "deny":
        _reject_plan(
            db,
            plan,
            actor,
            "policy_denied",
            "Current policy denies this remediation plan; execution rejected.",
            details={"reasons": [r.get("message") for r in fresh.get("reasons", [])]},
        )
    if fresh.get("decision") == "require_approval" and (approval is None or approval.status != RemediationApprovalStatus.approved):
        _reject_plan(
            db,
            plan,
            actor,
            "approval_required",
            "Current policy requires an approved plan before execution.",
        )

    validation_items: list[dict[str, Any]] = []
    resolved_steps: list[dict[str, Any]] = []
    for action in sorted(plan.actions, key=lambda a: a.sequence):
        result = validate_action(db, _validate_action_payload(action))
        if not result.get("valid"):
            _reject_plan(
                db,
                plan,
                actor,
                "validation_failed",
                f"Action #{action.sequence} ({action.action_type.value}) is no longer valid: "
                + "; ".join(str(e.get("message")) for e in result.get("errors", [])),
                details={"sequence": action.sequence, "errors": result.get("errors", [])},
            )
        try:
            binding = adapters.resolve_binding(db, action.action_type.value, action.target_kind, action.target_id, strict=True)
        except adapters.AdapterError as exc:
            _reject_plan(
                db,
                plan,
                actor,
                "adapter_unavailable",
                f"Action #{action.sequence} ({action.action_type.value}) cannot be executed: {exc.message}",
                details={"sequence": action.sequence},
            )
            binding = None
        operation = adapters.operation_for_action(action.action_type.value) or action.action_type.value
        validation_items.append(
            {
                "sequence": action.sequence,
                "action_type": action.action_type.value,
                "target": _target_payload(action),
                "valid": True,
                "resolved_parameters": result.get("parameters"),
                "adapter": binding.adapter_type.value if binding else "simulated",
                "binding": binding.name if binding else None,
                "operation": operation,
            }
        )
        resolved_steps.append(
            {"action": action, "binding": binding, "operation": operation}
        )
    if not resolved_steps:
        _reject_plan(db, plan, actor, "no_actions", f"Plan {plan.reference} has no executable actions.")

    timeout = int(timeout_seconds or DEFAULT_TIMEOUT_SECONDS)
    if timeout < 5 or timeout > 3600:
        raise ConflictError("timeout_seconds must be between 5 and 3600.")
    run = ExecutionRun(
        plan_id=plan.id,
        incident_id=plan.incident_id,
        idempotency_key=idempotency_key,
        requested_by=actor.id,
        requested_by_email=actor.email,
        status=ExecutionRunStatus.pending,
        stage_message="Execution accepted; pending validation.",
        timeout_at=now + timedelta(seconds=timeout),
        plan_digest=recomputed,
        authorization=_authorization_snapshot(plan, actor, fresh, now),
        validation={"checked_at": now.isoformat(), "checks": validation_items, "valid": True},
        rollback_status=RollbackStatus.not_available,
    )
    db.add(run)
    db.flush()
    run.reference  # noqa: B018 - number assigned by flush
    steps: list[ExecutionStep] = []
    for seq, item in enumerate(resolved_steps, start=1):
        action: RemediationAction = item["action"]
        binding = item["binding"]
        available, reason, rb_op, _source = _rollback_draft(action.action_type.value)
        step = ExecutionStep(
            run_id=run.id,
            sequence=seq,
            action_id=action.id,
            action_type=action.action_type.value,
            adapter=binding.adapter_type.value if binding else "simulated",
            operation=item["operation"],
            target=_target_payload(action),
            parameters=dict(action.parameters or {}),
            binding_id=binding.id if binding else None,
            status=ExecutionStepStatus.pending,
            idempotency_key=f"exec:{plan.id}:{seq}",
            rollback_operation=rb_op,
            rollback_parameters=None,
            rollback_available=available,
            rollback_reason=reason,
            rollback_status="pending",
            rollback_idempotency_key=f"rb:{plan.id}:{seq}",
            rollback_attempts=0,
        )
        db.add(step)
        steps.append(step)
    db.flush()
    run.rollback_contract = define_contract(steps)
    log_event(
        db,
        run,
        "info",
        "pending",
        f"Execution request accepted for plan {plan.reference} by {actor.email}.",
        {"plan_id": str(plan.id), "plan_digest": recomputed, "steps": len(steps), "timeout_seconds": timeout},
    )
    audit(
        db,
        actor,
        "execution.requested",
        run,
        details={
            "reference": run.reference,
            "plan_reference": plan.reference,
            "plan_digest": recomputed,
            "idempotency_key": idempotency_key,
            "timeout_seconds": timeout,
        },
    )
    incident_event(
        db,
        plan.incident_id,
        IncidentEventType.execution_started,
        f"Controlled execution {run.reference} accepted for approved plan {plan.reference}.",
        actor=actor,
        metadata={"run_id": str(run.id), "reference": run.reference, "plan_id": str(plan.id)},
    )
    plan.status = RemediationPlanStatus.executing
    plan.executing_started_at = now
    db.commit()

    return advance_run(db, run.id, worker="api")


def _rollback_draft(action_type: str) -> tuple[bool, str, str | None, str | None]:
    from app.execution.rollback import _cannot_rollback

    return _cannot_rollback(action_type)


def _set_action_status(plan: RemediationPlan | None, sequence: int, status: RemediationActionStatus, result: dict | None = None) -> None:
    if plan is None:
        return
    for action in plan.actions:
        if action.sequence == sequence:
            action.status = status
            if result is not None:
                action.result = result
            if status == RemediationActionStatus.executed:
                action.executed_at = utcnow()
            return


def _cancel_remaining(db: Session, run: ExecutionRun, actor: User | None, reason: str) -> None:
    now = utcnow()
    for step in sorted(run.steps, key=lambda s: s.sequence):
        if step.status == ExecutionStepStatus.pending:
            step.status = ExecutionStepStatus.skipped
            step.error_message = reason
        elif step.status == ExecutionStepStatus.executing:
            # No live worker remains; the outcome is unknown, so stop without retrying.
            step.status = ExecutionStepStatus.skipped
            step.finished_at = now
            step.error_message = "Cancelled while outcome was unknown; retry or roll back manually."
    plan = _plan_for_run(db, run)
    for step in run.steps:
        _set_action_status(plan, step.sequence, RemediationActionStatus.skipped)
    run.status = ExecutionRunStatus.cancelled
    run.cancel_requested = True
    run.finished_at = now
    run.stage_message = "Execution cancelled."
    run.error_message = reason
    if plan is not None and plan.status == RemediationPlanStatus.executing:
        plan.status = RemediationPlanStatus.cancelled
        plan.executed_at = now
    _refresh_rollback_status(run)
    log_event(db, run, "warning", "cancelled", reason)
    audit(db, actor, "execution.cancelled", run, details={"reference": run.reference, "reason": reason})
    incident_event(
        db,
        run.incident_id,
        IncidentEventType.execution_failed,
        f"Execution {run.reference} was cancelled: {reason}",
        actor=actor,
        metadata={"run_id": str(run.id), "reference": run.reference, "cancelled": True},
    )
    db.commit()


def _fail_run(
    db: Session,
    run: ExecutionRun,
    *,
    reason: str,
    actor: User | None = None,
    timed_out: bool = False,
    step: ExecutionStep | None = None,
) -> ExecutionRun:
    now = utcnow()
    for other in sorted(run.steps, key=lambda s: s.sequence):
        if other.status == ExecutionStepStatus.pending:
            other.status = ExecutionStepStatus.skipped
            other.error_message = f"Skipped because the run failed: {reason}"
        elif other.status == ExecutionStepStatus.executing and other is not step:
            other.status = ExecutionStepStatus.timed_out
            other.finished_at = now
            other.error_message = "Execution stopped because the run failed."
    plan = _plan_for_run(db, run)
    for other in run.steps:
        if other.status == ExecutionStepStatus.succeeded:
            _set_action_status(plan, other.sequence, RemediationActionStatus.executed, other.result)
        elif other.status in (ExecutionStepStatus.failed, ExecutionStepStatus.timed_out):
            _set_action_status(plan, other.sequence, RemediationActionStatus.failed, other.result)
        else:
            _set_action_status(plan, other.sequence, RemediationActionStatus.skipped)
    run.status = ExecutionRunStatus.timed_out if timed_out else ExecutionRunStatus.failed
    run.finished_at = now
    cancel_details: dict[str, Any] = {}
    if run.cancel_requested:
        cancel_reason = run.cancel_reason or run.error_message or "not recorded"
        cancel_details = {"cancel_requested": True, "cancel_reason": cancel_reason}
        run.error_message = f"{reason} (cancellation pending: {cancel_reason})"
    else:
        run.error_message = reason
    run.stage_message = "Timed out." if timed_out else "Execution failed."
    _refresh_rollback_status(run)
    if plan is not None and plan.status == RemediationPlanStatus.executing:
        plan.status = RemediationPlanStatus.failed
        plan.executed_at = now
    log_event(
        db,
        run,
        "error",
        run.status.value,
        run.error_message,
        {"step": step.sequence if step is not None else None, **cancel_details},
    )
    audit(
        db,
        actor,
        "execution.timed_out" if timed_out else "execution.failed",
        run,
        details={"reference": run.reference, "reason": reason, "step": step.sequence if step is not None else None, **cancel_details},
    )
    incident_event(
        db,
        run.incident_id,
        IncidentEventType.execution_failed,
        f"Execution {run.reference} {'timed out' if timed_out else 'failed'}: {reason}",
        actor=actor,
        metadata={"run_id": str(run.id), "reference": run.reference, "reason": reason, **cancel_details},
    )
    incident = db.get(Incident, run.incident_id)
    if incident is not None:
        escalation = escalate_incident(db, incident, reason=reason, actor=actor, run=run)
        run.authorization = {**(run.authorization or {}), "last_escalation": escalation}
    db.commit()
    return load_run(db, run.id)


def _step_binding(db: Session, step: ExecutionStep) -> adapters.InfrastructureBinding | None:
    if step.adapter == "simulated":
        return None
    return adapters.resolve_binding(db, step.action_type, (step.target or {}).get("kind") or "", (step.target or {}).get("id"), strict=True)


def _validate_stage(db: Session, run_id: uuid.UUID, worker: str, generation: int) -> None:
    run = load_run(db, run_id)
    now = utcnow()
    plan = _plan_for_run(db, run)
    failures = _plan_gate_checks(db, plan, run.plan_digest, now, allow_executing=True)
    fresh = _fresh_policy_for_plan(db, plan, now) if not failures else {}
    run = load_run(db, run_id, lock=True)
    if run.status != ExecutionRunStatus.validating or not _lease_held(run, worker, generation):
        db.rollback()
        return
    if run.cancel_requested:
        _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested before validation completed."))
        return
    plan = _plan_for_run(db, run)
    run.lease_expires_at = utcnow() + timedelta(seconds=LEASE_SECONDS)
    run.validation = {
        **(run.validation or {}),
        "revalidated_at": now.isoformat(),
        "revalidation_passed": not failures,
        "revalidation_failures": failures,
    }
    if failures:
        first = failures[0]
        reason = f"Validation failed ({first['code']}): {first['message']}"
        if plan.status in (
            RemediationPlanStatus.expired,
            RemediationPlanStatus.superseded,
        ):
            from app.remediation.service import _audit as remediation_audit

            remediation_audit(db, None, "plan.invalidated", "remediation_plan", plan.id, plan=plan, details={"reason": reason})
        _fail_run(db, run, reason=reason)
        return
    run.authorization = {
        **(run.authorization or {}),
        "validated_at": now.isoformat(),
        "policy_recheck": {
            "decision": fresh.get("decision"),
            "policy_name": fresh.get("policy_name"),
            "reasons": [r.get("message") for r in fresh.get("reasons", [])],
        },
    }
    run.status = ExecutionRunStatus.authorized
    run.stage_message = "Authorized after approval, digest, policy and target validation."
    log_event(
        db,
        run,
        "info",
        "validating",
        "Approval, digest, policy, stale-context and target validations passed; execution authorized.",
        {"plan_digest": run.plan_digest, "failures": 0},
    )
    audit(db, None, "execution.authorized", run, details={"reference": run.reference, "plan_digest": run.plan_digest})
    db.commit()


def _authorize_stage(db: Session, run_id: uuid.UUID, worker: str, generation: int) -> None:
    run = load_run(db, run_id)
    collected = None
    if not run.pre_state or not run.pre_state.get("targets"):
        collected = collect_state(db, run, phase="pre")
    run = load_run(db, run_id, lock=True)
    if run.status != ExecutionRunStatus.authorized or not _lease_held(run, worker, generation):
        db.rollback()
        return
    if run.cancel_requested:
        _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested before execution started."))
        return
    now = utcnow()
    if collected is not None and (not run.pre_state or not run.pre_state.get("targets")):
        run.pre_state = collected
    contract = materialize_contract(run, run.pre_state)
    run.rollback_contract = contract
    if run.rollback_status != RollbackStatus.completed:
        has_live_contract = contract["available_steps"] > 0 and any(step.adapter != "simulated" for step in run.steps)
        run.rollback_status = RollbackStatus.available if has_live_contract else RollbackStatus.not_available
    run.status = ExecutionRunStatus.executing
    run.started_at = run.started_at or now
    run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    run.stage_message = "Executing actions in order."
    log_event(
        db,
        run,
        "info",
        "authorized",
        f"Pre-action state captured; rollback contract materialized with {contract['available_steps']} reversible step(s).",
        {"rollback_available_steps": contract["available_steps"]},
    )
    audit(
        db,
        None,
        "execution.started",
        run,
        details={"reference": run.reference, "rollback_available_steps": contract["available_steps"]},
    )
    db.commit()


def _execute_stage(db: Session, run_id: uuid.UUID, worker: str, generation: int) -> None:
    run = load_run(db, run_id)
    for step_id in [step.id for step in sorted(run.steps, key=lambda s: s.sequence)]:
        # Lock the run row so a concurrent cancel or recovery serializes with step dispatch:
        # either it sees this step executing (and flags cancel_requested) or we see the run
        # already cancelled or recovered by a newer lease generation and never dispatch.
        run = load_run(db, run_id, lock=True)
        if run.status != ExecutionRunStatus.executing or not _lease_held(run, worker, generation):
            db.rollback()
            return
        step = next((s for s in run.steps if s.id == step_id), None)
        if step is None:
            db.rollback()
            continue
        if step.status == ExecutionStepStatus.executing:
            db.rollback()
            return
        if run.cancel_requested:
            _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested; remaining actions were not executed."))
            return
        if step.status == ExecutionStepStatus.succeeded:
            db.rollback()
            continue
        if step.status in (ExecutionStepStatus.failed, ExecutionStepStatus.timed_out, ExecutionStepStatus.skipped):
            db.rollback()
            continue
        now = utcnow()
        if run.timeout_at is not None and now >= as_utc(run.timeout_at):
            _fail_run(db, run, reason=f"Execution timed out before step #{step.sequence} started.", timed_out=True, step=step)
            return
        try:
            binding = _step_binding(db, step)
        except adapters.AdapterError as exc:
            step.status = ExecutionStepStatus.failed
            step.error_message = exc.message
            step.result = {"ok": False, "error": exc.message}
            step.finished_at = now
            _fail_run(db, run, reason=f"Step #{step.sequence} ({step.action_type}) cannot be dispatched: {exc.message}", step=step)
            return
        step.status = ExecutionStepStatus.executing
        step.attempts = (step.attempts or 0) + 1
        step.started_at = step.started_at or now
        step.timeout_at = now + timedelta(seconds=min(120, max(5, int((as_utc(run.timeout_at) - now).total_seconds()))))
        run.lease_owner = worker
        run.lease_generation = generation
        run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        run.stage_message = f"Executing step #{step.sequence}: {step.action_type}."
        log_event(
            db,
            run,
            "info",
            "executing",
            f"Step #{step.sequence} ({step.action_type}) dispatched to {step.adapter} adapter, operation '{step.operation}'.",
            {"sequence": step.sequence, "adapter": step.adapter, "idempotency_key": step.idempotency_key, "attempt": step.attempts},
        )
        audit(db, None, "execution.step_started", run, details={"sequence": step.sequence, "adapter": step.adapter, "attempt": step.attempts})
        db.commit()
        try:
            result = adapters.execute(
                binding,
                step.action_type,
                step.target or {},
                step.parameters or {},
                step.idempotency_key,
            )
        except adapters.AdapterError as exc:
            run = load_run(db, run_id, lock=True)
            if run.status != ExecutionRunStatus.executing or not _lease_held(run, worker, generation):
                db.rollback()
                return
            step = next(s for s in run.steps if s.id == step_id)
            step.status = ExecutionStepStatus.timed_out if exc.timed_out else ExecutionStepStatus.failed
            step.error_message = exc.message
            step.result = {"ok": False, "error": exc.message, "status_code": exc.status_code, "timed_out": exc.timed_out}
            step.finished_at = utcnow()
            _fail_run(
                db,
                run,
                reason=f"Step #{step.sequence} ({step.action_type}) {'timed out' if exc.timed_out else 'failed'}: {exc.message}",
                step=step,
                timed_out=exc.timed_out,
            )
            return
        run = load_run(db, run_id, lock=True)
        if run.status != ExecutionRunStatus.executing or not _lease_held(run, worker, generation):
            db.rollback()
            return
        step = next(s for s in run.steps if s.id == step_id)
        step.status = ExecutionStepStatus.succeeded
        step.result = result.as_dict()
        step.error_message = None
        step.finished_at = utcnow()
        run.lease_expires_at = utcnow() + timedelta(seconds=LEASE_SECONDS)
        plan = _plan_for_run(db, run)
        _set_action_status(plan, step.sequence, RemediationActionStatus.executed, step.result)
        log_event(
            db,
            run,
            "info",
            "executing",
            f"Step #{step.sequence} ({step.action_type}) succeeded: {result.message}",
            {"sequence": step.sequence, "result": step.result},
        )
        audit(
            db,
            None,
            "execution.step_succeeded",
            run,
            details={"sequence": step.sequence, "action_type": step.action_type, "result": step.result},
        )
        db.commit()
        if run.timeout_at is not None and utcnow() >= as_utc(run.timeout_at):
            run = load_run(db, run_id, lock=True)
            if run.status != ExecutionRunStatus.executing or not _lease_held(run, worker, generation):
                db.rollback()
                return
            _fail_run(db, run, reason="Execution timed out after the last step completed.", timed_out=True)
            return
    run = load_run(db, run_id, lock=True)
    if run.status != ExecutionRunStatus.executing or not _lease_held(run, worker, generation):
        db.rollback()
        return
    if run.cancel_requested:
        _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested; remaining actions were not executed."))
        return
    run.lease_expires_at = utcnow() + timedelta(seconds=LEASE_SECONDS)
    run.status = ExecutionRunStatus.verifying
    run.stage_message = "Collecting fresh telemetry and verifying recovery."
    log_event(db, run, "info", "verifying", "All steps succeeded; starting post-action verification.", {})
    db.commit()


def _verify_stage(db: Session, run_id: uuid.UUID, worker: str, generation: int) -> None:
    run = load_run(db, run_id, lock=True)
    if run.status != ExecutionRunStatus.verifying or not _lease_held(run, worker, generation):
        db.rollback()
        return
    if run.cancel_requested:
        _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested before verification completed."))
        return
    pre_state = run.pre_state or {}
    started_at = run.started_at
    db.rollback()
    # Collect and evaluate outside the row lock; the worker never holds the lock across network I/O.
    run = load_run(db, run_id)
    post_state = collect_state(db, run, phase="post")
    result = evaluate(run, pre_state, post_state)
    run = load_run(db, run_id, lock=True)
    if run.status != ExecutionRunStatus.verifying or not _lease_held(run, worker, generation):
        db.rollback()
        return
    if run.cancel_requested:
        _cancel_remaining(db, run, None, _cancel_reason(run, "Cancellation requested before verification completed."))
        return
    now = utcnow()
    run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    run.post_state = post_state
    run.verification_result = result
    verification_status = VerificationStatus(result["status"])
    duration_ms = int((now - as_utc(started_at)).total_seconds() * 1000) if started_at else None
    record = db.scalar(select(ExecutionVerification).where(ExecutionVerification.run_id == run.id))
    if record is None:
        record = ExecutionVerification(run_id=run.id)
        db.add(record)
    record.status = verification_status
    record.criteria = result["criteria"]
    record.pre_state = pre_state
    record.post_state = post_state
    record.telemetry = post_state.get("telemetry") or {}
    record.alerts = post_state.get("alerts") or {}
    record.availability = result["availability"]
    record.outcome_confirmed = bool(result["outcome_confirmed"])
    record.regression_detected = bool(result["regression_detected"])
    record.evidence = {
        "metrics": result["metrics"],
        "outcome": result["outcome"],
        "criteria": result["criteria"],
        "summary": result["summary"],
    }
    record.summary = result["summary"]
    record.duration_ms = duration_ms
    run.verification_result = {**result, "evaluated_at": now.isoformat(), "duration_ms": duration_ms}
    plan = _plan_for_run(db, run)
    if verification_status == VerificationStatus.passed:
        run.status = ExecutionRunStatus.succeeded
        run.recovery_verified = True
        run.finished_at = now
        run.stage_message = "Recovery executed and verified."
        _refresh_rollback_status(run)
        if plan is not None and plan.status == RemediationPlanStatus.executing:
            plan.status = RemediationPlanStatus.executed
            plan.executed_at = now
        log_event(db, run, "info", "verifying", result["summary"], {"criteria": result["criteria"]})
        audit(db, None, "execution.verification_passed", run, details={"reference": run.reference, "summary": result["summary"]})
        audit(db, None, "execution.succeeded", run, details={"reference": run.reference, "recovery_verified": True})
        incident_event(
            db,
            run.incident_id,
            IncidentEventType.execution_succeeded,
            f"Execution {run.reference} succeeded and recovery was independently verified.",
            metadata={"run_id": str(run.id), "reference": run.reference, "verification": "passed"},
        )
        db.commit()
        return
    failed_criteria = [c for c in result["criteria"] if not c["passed"]]
    reason = f"Recovery verification failed: {result['summary']}"
    run.recovery_verified = False
    run.status = ExecutionRunStatus.failed
    run.finished_at = now
    run.error_message = reason
    run.stage_message = "Executed, but recovery verification failed."
    _refresh_rollback_status(run)
    if plan is not None and plan.status == RemediationPlanStatus.executing:
        plan.status = RemediationPlanStatus.failed
        plan.executed_at = now
    recommendation = (
        "Rollback recommended: regression detected after execution."
        if result["regression_detected"]
        else "Rollback recommended where a safe contract is available; review evidence."
    )
    run.verification_result = {**(run.verification_result or {}), "rollback_recommended": True, "recommendation": recommendation}
    log_event(
        db,
        run,
        "error",
        "verifying",
        f"{reason} {recommendation}",
        {"failed_criteria": [c["name"] for c in failed_criteria], "regression_detected": result["regression_detected"]},
    )
    audit(
        db,
        None,
        "execution.verification_failed",
        run,
        details={
            "reference": run.reference,
            "failed_criteria": [c["name"] for c in failed_criteria],
            "regression_detected": result["regression_detected"],
            "recommendation": recommendation,
        },
    )
    audit(db, None, "execution.failed", run, details={"reference": run.reference, "reason": reason})
    incident_event(
        db,
        run.incident_id,
        IncidentEventType.execution_failed,
        f"Execution {run.reference} executed its actions but failed recovery verification.",
        metadata={"run_id": str(run.id), "reference": run.reference, "reason": reason},
    )
    incident_event(
        db,
        run.incident_id,
        IncidentEventType.remediation_verification_failed,
        f"Execution {run.reference} executed actions but verification failed: {', '.join(c['name'] for c in failed_criteria)}.",
        metadata={
            "run_id": str(run.id),
            "reference": run.reference,
            "failed_criteria": [c["name"] for c in failed_criteria],
            "regression_detected": result["regression_detected"],
            "recommendation": recommendation,
            "rollback_available": run.rollback_status == RollbackStatus.available,
        },
    )
    incident = db.get(Incident, run.incident_id)
    if incident is not None:
        escalation = escalate_incident(
            db,
            incident,
            reason=f"recovery verification failed for execution {run.reference}",
            run=run,
        )
        run.authorization = {**(run.authorization or {}), "last_escalation": escalation}
    db.commit()


def advance_run(db: Session, run_id: uuid.UUID, *, worker: str = "worker") -> ExecutionRun:
    """Drive a run through its stages, committing at every stage boundary."""
    for _ in range(12):
        run = load_run(db, run_id, lock=True)
        if run.status in TERMINAL_STATUSES or run.status == ExecutionRunStatus.rolling_back:
            db.rollback()
            return run
        lease = as_utc(run.lease_expires_at)
        if lease is not None and lease > utcnow() and run.lease_owner not in (None, worker):
            # Another worker holds a live lease; let it finish instead of stealing the run.
            db.rollback()
            return run
        generation = _claim_lease(run, worker)
        status = run.status
        if status == ExecutionRunStatus.pending:
            run.status = ExecutionRunStatus.validating
            run.stage_message = "Validating approval, plan digest, policy and targets."
            log_event(db, run, "info", "pending", "Execution entered validation.", {"plan_digest": run.plan_digest})
            db.commit()
            continue
        if status not in (
            ExecutionRunStatus.validating,
            ExecutionRunStatus.authorized,
            ExecutionRunStatus.executing,
            ExecutionRunStatus.verifying,
        ):
            db.rollback()
            return run
        # Persist the new lease generation before doing stage work outside the lock.
        db.commit()
        if status == ExecutionRunStatus.validating:
            _validate_stage(db, run_id, worker, generation)
        elif status == ExecutionRunStatus.authorized:
            _authorize_stage(db, run_id, worker, generation)
        elif status == ExecutionRunStatus.executing:
            _execute_stage(db, run_id, worker, generation)
        else:
            _verify_stage(db, run_id, worker, generation)
    return load_run(db, run_id)


def cancel_execution_run(
    db: Session,
    run_id: uuid.UUID,
    actor: User,
    *,
    note: str | None = None,
) -> ExecutionRun:
    if not has_permission(actor, Permission.EXECUTION_OPERATE):
        raise ForbiddenError("Only administrators and operators can cancel executions.")
    run = load_run(db, run_id, lock=True)
    if run.status == ExecutionRunStatus.cancelled:
        db.rollback()
        return run
    if run.status in TERMINAL_STATUSES:
        raise ConflictError(f"Execution {run.reference} already finished with status '{run.status.value}'.")
    reason = f"Execution cancelled by {actor.email}" + (f": {note}" if note else ".")
    if run.status == ExecutionRunStatus.executing and any(
        step.status == ExecutionStepStatus.executing for step in run.steps
    ):
        # A worker may still be inside an adapter call; flag it and stop at the next boundary.
        run.cancel_requested = True
        if not run.cancel_reason:
            run.cancel_reason = reason
        run.stage_message = "Cancellation requested; stopping after the current step."
        log_event(db, run, "warning", "executing", f"Cancellation requested by {actor.email}.", {"note": note})
        audit(db, actor, "execution.cancel_requested", run, details={"reference": run.reference, "note": note})
        db.commit()
        return load_run(db, run.id)
    run.cancel_requested = True
    _cancel_remaining(db, run, actor, _cancel_reason(run, reason))
    return load_run(db, run.id)


def recover_execution_runs(
    db: Session,
    *,
    now: datetime | None = None,
    run_id: uuid.UUID | None = None,
    worker: str = "recovery",
) -> list[ExecutionRun]:
    """Resume runs whose worker lease expired (worker restart or crash)."""
    now = now or utcnow()
    stmt = select(ExecutionRun.id).where(ExecutionRun.status.in_(list(ACTIVE_STATUSES)))
    if run_id is not None:
        stmt = stmt.where(ExecutionRun.id == run_id)
    candidates = list(db.scalars(stmt))
    resumed: list[ExecutionRun] = []
    for candidate_id in candidates:
        # Claim under a row lock: two recovery workers cannot both see the expired lease
        # and claim the same run. The claim is committed before dispatch.
        run = load_run(db, candidate_id, lock=True)
        if run.status not in ACTIVE_STATUSES:
            db.rollback()
            continue
        lease = as_utc(run.lease_expires_at)
        if lease is not None and lease > now:
            db.rollback()
            continue
        previous_owner = run.lease_owner or "unknown"
        previous_generation = int(run.lease_generation or 0)
        generation = _claim_lease(run, worker, utcnow())
        log_event(
            db,
            run,
            "warning",
            "recovery",
            f"Recovering execution in stage '{run.status.value}' after lease expiry of worker '{previous_owner}'.",
            {"previous_worker": previous_owner, "stage": run.status.value, "previous_lease_generation": previous_generation},
        )
        audit(
            db,
            None,
            "execution.recovered",
            run,
            details={
                "stage": run.status.value,
                "previous_worker": previous_owner,
                "previous_lease_generation": previous_generation,
                "lease_generation": generation,
            },
        )
        retry_failure: str | None = None
        for step in sorted(run.steps, key=lambda s: s.sequence):
            if step.status != ExecutionStepStatus.executing:
                continue
            if (step.attempts or 0) <= MAX_STEP_RETRIES:
                step.status = ExecutionStepStatus.pending
                log_event(
                    db,
                    run,
                    "warning",
                    "recovery",
                    f"Step #{step.sequence} outcome unknown after worker loss; retrying idempotently with the same idempotency key.",
                    {"sequence": step.sequence, "idempotency_key": step.idempotency_key, "attempt": step.attempts},
                )
            else:
                step.status = ExecutionStepStatus.timed_out
                step.finished_at = utcnow()
                step.error_message = "Interrupted too many times; step abandoned during recovery."
                retry_failure = f"Step #{step.sequence} ({step.action_type}) did not complete after {step.attempts} attempts."
        db.commit()
        if retry_failure is not None:
            run = load_run(db, run.id)
            resumed.append(_fail_run(db, run, reason=retry_failure))
            continue
        resumed.append(advance_run(db, run.id, worker=worker))
    return resumed


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
