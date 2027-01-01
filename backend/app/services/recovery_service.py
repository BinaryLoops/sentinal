"""Milestone 16 P4: recovery plans and recovery execution orchestration."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.models.reliability import (
    RecoveryDrill,
    RecoveryExecution,
    RecoveryPlan,
    RecoveryStep,
    RecoveryStepExecution,
)
from app.models.enums import (
    RecoveryExecutionMode,
    RecoveryExecutionStatus,
    RecoveryPlanStatus,
    RecoveryStepOutcome,
    RecoveryStepStatus,
    RecoveryStepType,
)
from app.reliability.recovery_steps import (
    apply_step_outcome,
    planned_rto_minutes,
    propagate_readiness,
    validate_plan_steps,
)
from app.services.reliability_service import _audit, _jsonable, _now, _org, _page

STEP_KEY_PREFIX = "s"


def _get_plan(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> RecoveryPlan:
    row = db.get(RecoveryPlan, plan_id)
    if row is None or row.organization_id != org:
        raise NotFoundError("Recovery plan not found")
    return row


def _get_execution(db: Session, org: uuid.UUID, execution_id: uuid.UUID) -> RecoveryExecution:
    row = db.get(RecoveryExecution, execution_id)
    if row is None or row.organization_id != org:
        raise NotFoundError("Recovery execution not found")
    return row


def _steps(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> list[RecoveryStep]:
    return list(
        db.scalars(
            select(RecoveryStep)
            .where(RecoveryStep.organization_id == org, RecoveryStep.recovery_plan_id == plan_id)
            .order_by(RecoveryStep.step_order)
        ).all()
    )


def _step_dict(step: RecoveryStep) -> dict[str, Any]:
    return {
        "id": step.id,
        "recovery_plan_id": step.recovery_plan_id,
        "step_order": step.step_order,
        "name": step.name,
        "description": step.description,
        "step_type": step.step_type,
        "depends_on": list(step.depends_on or []),
        "expected_duration_minutes": step.expected_duration_minutes,
        "is_optional": step.is_optional,
        "is_automated": step.is_automated,
        "assignee_role": step.assignee_role,
        "required_permission": step.required_permission,
        "validation_criteria": step.validation_criteria,
        "linked_remediation_action_id": step.linked_remediation_action_id,
        "linked_command_template_id": step.linked_command_template_id,
        "captures_data_point": step.captures_data_point,
    }


def _plan_detail(db: Session, org: uuid.UUID, plan: RecoveryPlan) -> dict[str, Any]:
    steps = _steps(db, org, plan.id)
    by_id = {s.id: s for s in steps}
    critical_path = [
        s.step_order
        for s in sorted(steps, key=lambda s: s.step_order)
        if any(dep in by_id for dep in (s.depends_on or []))
    ]
    return {
        "id": plan.id,
        "dr_plan_id": plan.dr_plan_id,
        "service_id": plan.service_id,
        "name": plan.name,
        "description": plan.description,
        "status": plan.status,
        "version": plan.version,
        "estimated_rto_minutes": plan.estimated_rto_minutes,
        "estimated_rpo_minutes": plan.estimated_rpo_minutes,
        "activation_conditions": plan.activation_conditions,
        "author_id": plan.author_id,
        "approved_by": plan.approved_by,
        "approved_at": plan.approved_at,
        "steps": [_step_dict(s) for s in steps],
        "critical_path": critical_path,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


def _validate_steps_input(payload: Any) -> tuple[list[dict[str, Any]], float]:
    steps = payload.steps
    if any(s.is_automated for s in steps):
        raise UnprocessableError(
            "Automated recovery steps are not supported in v1",
            details={"reason": "manual_only_v1"},
        )
    engine_steps: list[dict[str, Any]] = []
    id_to_key: dict[int, str] = {}
    errors: list[dict[str, Any]] = []
    seen_order: set[int] = set()
    for s in steps:
        if s.step_order in seen_order:
            errors.append({"code": "step_order_duplicate", "field": "step_order", "message": f"duplicate step_order {s.step_order}"})
        seen_order.add(s.step_order)
        key = f"{STEP_KEY_PREFIX}{s.step_order}"
        id_to_key[s.step_order] = key
    for s in steps:
        missing = [u for u in s.depends_on if u not in id_to_key]
        if missing:
            errors.append({"code": "unknown_dependency", "field": "depends_on", "message": f"unknown depends_on {missing}"})
        engine_steps.append(
            {
                "step_key": id_to_key[s.step_order],
                "name": s.name,
                "depends_on": [id_to_key[u] for u in s.depends_on if u in id_to_key],
                "expected_duration_minutes": s.expected_duration_minutes,
                "optional": s.is_optional,
                "order": s.step_order,
            }
        )
    engine_errors = validate_plan_steps(engine_steps)
    if errors or engine_errors:
        raise BadRequestError(
            "Recovery plan steps are invalid",
            details={"reason": "invalid_recovery_plan", "errors": errors + engine_errors},
        )
    return engine_steps, float(planned_rto_minutes(engine_steps) or 0.0)


def _write_steps(db: Session, org: uuid.UUID, plan: RecoveryPlan, payload: Any) -> None:
    old = _steps(db, org, plan.id)
    old_by_order = {s.step_order: s for s in old}
    key_to_order = {f"{STEP_KEY_PREFIX}{s.step_order}": s.step_order for s in payload.steps}
    for s in old:
        db.delete(s)
    db.flush()
    new_by_order: dict[int, RecoveryStep] = {}
    for s in payload.steps:
        row = RecoveryStep(
            organization_id=org,
            recovery_plan_id=plan.id,
            step_order=s.step_order,
            name=s.name,
            description=s.description,
            step_type=s.step_type,
            depends_on=[],
            expected_duration_minutes=s.expected_duration_minutes,
            is_optional=s.is_optional,
            is_automated=s.is_automated,
            assignee_role=s.assignee_role,
            required_permission=s.required_permission,
            validation_criteria=s.validation_criteria,
            linked_remediation_action_id=s.linked_remediation_action_id,
            linked_command_template_id=s.linked_command_template_id,
            captures_data_point=s.captures_data_point,
        )
        db.add(row)
        new_by_order[s.step_order] = row
    db.flush()
    # Store dependency ids after rows have ids.
    for s in payload.steps:
        row = new_by_order[s.step_order]
        deps = []
        for dep_order in s.depends_on:
            target = new_by_order.get(dep_order) or old_by_order.get(dep_order)
            if target is not None and target.id is not None:
                deps.append(str(target.id))
        row.depends_on = deps
    db.flush()


def list_plans(
    db: Session,
    org: uuid.UUID,
    *,
    status: str | None = None,
    dr_plan_id: uuid.UUID | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(RecoveryPlan).where(RecoveryPlan.organization_id == org)
    if status:
        try:
            stmt = stmt.where(RecoveryPlan.status == RecoveryPlanStatus(status))
        except ValueError:
            raise BadRequestError("Invalid status filter", details={"reason": "invalid_status"})
    if dr_plan_id is not None:
        stmt = stmt.where(RecoveryPlan.dr_plan_id == dr_plan_id)
    if service_id is not None:
        stmt = stmt.where(RecoveryPlan.service_id == service_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(RecoveryPlan.created_at.desc()).limit(limit).offset(offset)).all()
    return _page([_plan_detail(db, org, p) for p in rows], int(total), limit, offset)


def create_plan(db: Session, org: uuid.UUID, user_id: uuid.UUID, payload: Any) -> dict[str, Any]:
    _, rto = _validate_steps_input(payload)
    plan = RecoveryPlan(
        organization_id=org,
        dr_plan_id=payload.dr_plan_id,
        service_id=payload.service_id,
        name=payload.name.strip(),
        description=payload.description,
        status=RecoveryPlanStatus.draft,
        version=1,
        estimated_rto_minutes=int(round(rto)),
        estimated_rpo_minutes=payload.estimated_rpo_minutes,
        activation_conditions=payload.activation_conditions,
        author_id=user_id,
        created_by=user_id,
        updated_by=user_id,
    )
    db.add(plan)
    db.flush()
    _write_steps(db, org, plan, payload)
    _audit(db, org, user_id, "reliability.recovery_plan.created", "recovery_plan", plan.id, {"name": plan.name})
    db.commit()
    db.refresh(plan)
    return _plan_detail(db, org, plan)


def get_plan(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> dict[str, Any]:
    return _plan_detail(db, org, _get_plan(db, org, plan_id))


def update_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    if plan.status == RecoveryPlanStatus.retired:
        raise ConflictError("Retired recovery plans cannot be edited", details={"reason": "recovery_plan_retired"})
    if payload.expected_version != plan.version:
        raise ConflictError("Recovery plan version does not match", details={"reason": "version_conflict"})
    _, rto = _validate_steps_input(payload)
    plan.name = payload.name.strip()
    plan.description = payload.description
    plan.dr_plan_id = payload.dr_plan_id
    plan.service_id = payload.service_id
    plan.estimated_rto_minutes = int(round(rto))
    plan.estimated_rpo_minutes = payload.estimated_rpo_minutes
    plan.activation_conditions = payload.activation_conditions
    plan.updated_by = user_id
    if plan.status == RecoveryPlanStatus.approved:
        plan.status = RecoveryPlanStatus.draft
        plan.version = plan.version + 1
    _write_steps(db, org, plan, payload)
    _audit(db, org, user_id, "reliability.recovery_plan.updated", "recovery_plan", plan.id, {"version": plan.version})
    db.commit()
    db.refresh(plan)
    return _plan_detail(db, org, plan)


def approve_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    if plan.author_id is not None and plan.author_id == user_id:
        raise ConflictError(
            "The recovery plan author cannot approve their own plan",
            details={"reason": "separation_of_duties"},
        )
    if plan.status != RecoveryPlanStatus.draft:
        raise ConflictError(
            "Recovery plan must be draft before approval",
            details={"reason": "invalid_status_transition"},
        )
    plan.status = RecoveryPlanStatus.approved
    plan.approved_by = user_id
    plan.approved_at = _now()
    plan.updated_by = user_id
    _audit(db, org, user_id, "reliability.recovery_plan.approved", "recovery_plan", plan.id, {"version": plan.version})
    db.commit()
    db.refresh(plan)
    return _plan_detail(db, org, plan)


def retire_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    plan.status = RecoveryPlanStatus.retired
    plan.updated_by = user_id
    _audit(db, org, user_id, "reliability.recovery_plan.retired", "recovery_plan", plan.id, {})
    db.commit()
    db.refresh(plan)
    return _plan_detail(db, org, plan)


def _step_execution_dict(row: RecoveryStepExecution) -> dict[str, Any]:
    return {
        "id": row.id,
        "execution_id": row.execution_id,
        "step_id": row.step_id,
        "step_order": row.step_order,
        "step_name": row.step_name,
        "step_type": row.step_type,
        "depends_on": list(row.depends_on or []),
        "is_optional": row.is_optional,
        "status": row.status,
        "outcome": row.outcome,
        "started_at": row.started_at,
        "completed_at": row.completed_at,
        "completed_by": row.completed_by,
        "attempts": row.attempts,
        "notes": row.notes,
        "evidence": _jsonable(row.evidence or {}),
    }


def _step_rows(db: Session, org: uuid.UUID, execution_id: uuid.UUID) -> list[RecoveryStepExecution]:
    return list(
        db.scalars(
            select(RecoveryStepExecution)
            .where(
                RecoveryStepExecution.organization_id == org,
                RecoveryStepExecution.execution_id == execution_id,
            )
            .order_by(RecoveryStepExecution.step_order)
        ).all()
    )


def _execution_detail(db: Session, org: uuid.UUID, execution: RecoveryExecution) -> dict[str, Any]:
    rows = _step_rows(db, org, execution.id)
    counts = {status.value: 0 for status in RecoveryStepStatus}
    for row in rows:
        counts[row.status.value] = counts.get(row.status.value, 0) + 1
    return {
        "id": execution.id,
        "recovery_plan_id": execution.recovery_plan_id,
        "plan_version": execution.plan_version,
        "plan_snapshot": _jsonable(execution.plan_snapshot or {}),
        "drill_id": execution.drill_id,
        "incident_id": execution.incident_id,
        "mode": execution.mode,
        "status": execution.status,
        "started_by": execution.started_by,
        "approved_by": execution.approved_by,
        "approved_at": execution.approved_at,
        "failure_declared_at": execution.failure_declared_at,
        "started_at": execution.started_at,
        "completed_at": execution.completed_at,
        "paused_at": execution.paused_at,
        "paused_reason": execution.paused_reason,
        "abort_reason": execution.abort_reason,
        "current_step_id": execution.current_step_id,
        "rto_target_minutes": execution.rto_target_minutes,
        "rpo_target_minutes": execution.rpo_target_minutes,
        "rto_achieved_minutes": execution.rto_achieved_minutes,
        "rpo_achieved_minutes": execution.rpo_achieved_minutes,
        "objective_met": execution.objective_met,
        "notes": execution.notes,
        "steps": [_step_execution_dict(r) for r in rows],
        "rollup": {"counts": counts, "total": len(rows)},
        "created_at": execution.created_at,
        "updated_at": execution.updated_at,
    }


def _engine_steps(rows: list[RecoveryStepExecution]) -> list[dict[str, Any]]:
    key = {str(r.step_id): f"s{r.step_order}" for r in rows if r.step_id is not None}
    return [
        {
            "step_key": f"s{r.step_order}",
            "name": r.step_name,
            "depends_on": [key[d] for d in (r.depends_on or []) if d in key],
            "expected_duration_minutes": 0,
            "optional": r.is_optional,
            "order": r.step_order,
        }
        for r in rows
    ]


def _statuses(rows: list[RecoveryStepExecution]) -> dict[str, str]:
    return {f"s{r.step_order}": r.status.value for r in rows}


def _apply_statuses(rows: list[RecoveryStepExecution], statuses: dict[str, str]) -> None:
    for r in rows:
        value = statuses.get(f"s{r.step_order}")
        if value:
            r.status = RecoveryStepStatus(value)


def _snapshot(plan: RecoveryPlan, steps: list[RecoveryStep]) -> dict[str, Any]:
    by_id = {s.id: s for s in steps}
    return {
        "plan": {
            "id": str(plan.id),
            "name": plan.name,
            "version": plan.version,
            "estimated_rto_minutes": plan.estimated_rto_minutes,
            "estimated_rpo_minutes": plan.estimated_rpo_minutes,
        },
        "steps": [
            {
                **_step_dict(s),
                "id": str(s.id),
                "recovery_plan_id": str(s.recovery_plan_id),
                "depends_on": [str(d) for d in (s.depends_on or []) if d in by_id],
                "linked_remediation_action_id": str(s.linked_remediation_action_id) if s.linked_remediation_action_id else None,
                "linked_command_template_id": str(s.linked_command_template_id) if s.linked_command_template_id else None,
            }
            for s in steps
        ],
    }


def _prepare_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution: RecoveryExecution, plan: RecoveryPlan
) -> None:
    steps = _steps(db, org, plan.id)
    execution.plan_snapshot = _snapshot(plan, steps)
    execution.rto_target_minutes = plan.estimated_rto_minutes
    execution.rpo_target_minutes = plan.estimated_rpo_minutes
    rows: list[RecoveryStepExecution] = []
    for s in steps:
        row = RecoveryStepExecution(
            organization_id=org,
            execution_id=execution.id,
            step_id=s.id,
            step_order=s.step_order,
            step_name=s.name,
            step_type=s.step_type,
            depends_on=list(s.depends_on or []),
            is_optional=s.is_optional,
            status=RecoveryStepStatus.pending,
            outcome=None,
            attempts=0,
            notes="",
            evidence={},
        )
        db.add(row)
        rows.append(row)
    db.flush()
    _apply_statuses(rows, propagate_readiness(_engine_steps(rows), _statuses(rows)))
    db.flush()


def _begin_execution(execution: RecoveryExecution, user_id: uuid.UUID) -> None:
    execution.status = RecoveryExecutionStatus.in_progress
    execution.started_by = user_id
    execution.started_at = _now()


def list_executions(
    db: Session,
    org: uuid.UUID,
    *,
    status: str | None = None,
    incident_id: uuid.UUID | None = None,
    recovery_plan_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(RecoveryExecution).where(RecoveryExecution.organization_id == org)
    if status:
        try:
            stmt = stmt.where(RecoveryExecution.status == RecoveryExecutionStatus(status))
        except ValueError:
            raise BadRequestError("Invalid status filter", details={"reason": "invalid_status"})
    if incident_id is not None:
        stmt = stmt.where(RecoveryExecution.incident_id == incident_id)
    if recovery_plan_id is not None:
        stmt = stmt.where(RecoveryExecution.recovery_plan_id == recovery_plan_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(RecoveryExecution.created_at.desc()).limit(limit).offset(offset)).all()
    return _page([_execution_detail(db, org, e) for e in rows], int(total), limit, offset)


def create_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, payload: Any, *, can_approve: bool
) -> dict[str, Any]:
    plan = _get_plan(db, org, payload.recovery_plan_id)
    if plan.status != RecoveryPlanStatus.approved:
        raise ConflictError(
            "Recovery plan must be approved before execution",
            details={"reason": "recovery_plan_not_approved"},
        )
    execution = RecoveryExecution(
        organization_id=org,
        recovery_plan_id=plan.id,
        plan_version=plan.version,
        drill_id=payload.drill_id,
        incident_id=payload.incident_id,
        mode=payload.mode,
        status=RecoveryExecutionStatus.planned,
        failure_declared_at=payload.failure_declared_at,
        notes=payload.notes,
    )
    db.add(execution)
    db.flush()
    _prepare_execution(db, org, user_id, execution, plan)
    if payload.start:
        if payload.incident_id is not None and not can_approve:
            execution.status = RecoveryExecutionStatus.awaiting_approval
        else:
            _begin_execution(execution, user_id)
    _audit(db, org, user_id, "reliability.recovery_execution.created", "recovery_execution", execution.id,
           {"recovery_plan_id": str(plan.id), "status": execution.status})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def get_execution(db: Session, org: uuid.UUID, execution_id: uuid.UUID) -> dict[str, Any]:
    return _execution_detail(db, org, _get_execution(db, org, execution_id))


def _lock_execution(db: Session, org: uuid.UUID, execution_id: uuid.UUID) -> RecoveryExecution:
    row = db.scalars(
        select(RecoveryExecution)
        .where(RecoveryExecution.organization_id == org, RecoveryExecution.id == execution_id)
        .with_for_update()
    ).first()
    if row is None:
        raise NotFoundError("Recovery execution not found")
    return row


def start_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID, *, can_approve: bool
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status != RecoveryExecutionStatus.planned:
        raise ConflictError("Only planned executions can be started", details={"reason": "invalid_status_transition"})
    if execution.incident_id is not None and not can_approve:
        execution.status = RecoveryExecutionStatus.awaiting_approval
    else:
        _begin_execution(execution, user_id)
    _audit(db, org, user_id, "reliability.recovery_execution.started", "recovery_execution", execution.id,
           {"status": execution.status})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def approve_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status != RecoveryExecutionStatus.awaiting_approval:
        raise ConflictError("Execution is not awaiting approval", details={"reason": "invalid_status_transition"})
    if execution.started_by is not None and execution.started_by == user_id:
        raise ConflictError("Requester cannot approve their own execution", details={"reason": "separation_of_duties"})
    execution.approved_by = user_id
    execution.approved_at = _now()
    _begin_execution(execution, execution.started_by or user_id)
    _audit(db, org, user_id, "reliability.recovery_execution.approved", "recovery_execution", execution.id, {})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def _find_step_execution(
    db: Session, org: uuid.UUID, execution_id: uuid.UUID, step_execution_id: uuid.UUID
) -> RecoveryStepExecution:
    row = db.get(RecoveryStepExecution, step_execution_id)
    if (
        row is None
        or row.organization_id != org
        or row.execution_id != execution_id
    ):
        raise NotFoundError("Recovery step execution not found")
    return row


def start_step(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID, step_execution_id: uuid.UUID
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    step = _find_step_execution(db, org, execution_id, step_execution_id)
    if execution.status != RecoveryExecutionStatus.in_progress:
        raise ConflictError("Execution is not in progress", details={"reason": "invalid_status_transition"})
    if step.status != RecoveryStepStatus.ready:
        raise ConflictError("Step is not ready", details={"reason": "invalid_status_transition"})
    step.status = RecoveryStepStatus.in_progress
    step.started_at = _now()
    step.attempts = (step.attempts or 0) + 1
    execution.current_step_id = step.step_id
    _audit(db, org, user_id, "reliability.recovery_step.started", "recovery_step_execution", step.id,
           {"execution_id": str(execution.id), "step": step.step_name})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def complete_step(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID,
    execution_id: uuid.UUID,
    step_execution_id: uuid.UUID,
    payload: Any,
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    step = _find_step_execution(db, org, execution_id, step_execution_id)
    if execution.status != RecoveryExecutionStatus.in_progress:
        raise ConflictError("Execution is not in progress", details={"reason": "invalid_status_transition"})
    if step.status not in (RecoveryStepStatus.in_progress, RecoveryStepStatus.ready):
        raise ConflictError("Step cannot be completed from its current status", details={"reason": "invalid_status_transition"})
    if step.step_type in (RecoveryStepType.verification, RecoveryStepType.evidence_capture) and not payload.evidence:
        raise BadRequestError(
            "Evidence is required for verification and evidence_capture steps",
            details={"reason": "evidence_required"},
        )
    outcome_map = {
        RecoveryStepOutcome.success: "completed",
        RecoveryStepOutcome.failure: "failed",
        RecoveryStepOutcome.skipped: "skipped",
    }
    outcome_key = outcome_map[payload.outcome]
    rows = _step_rows(db, org, execution.id)
    engine_steps = _engine_steps(rows)
    statuses = _statuses(rows)
    result = apply_step_outcome(engine_steps, statuses, f"s{step.step_order}", outcome_key)
    step.outcome = payload.outcome
    step.completed_at = _now()
    step.completed_by = user_id
    step.notes = payload.notes
    step.evidence = dict(payload.evidence or {})
    _apply_statuses(rows, result["step_statuses"])
    manifest_status = result["execution_status"]
    if manifest_status == "failed" and result["failed_required_steps"]:
        execution.status = RecoveryExecutionStatus.failed
    elif manifest_status == "completed":
        execution.completed_at = _now()
        execution.status = RecoveryExecutionStatus.completed
        _compute_objectives(execution, payload.consistent_point_at)
    ready_rows = [r for r in rows if r.status == RecoveryStepStatus.ready]
    execution.current_step_id = (ready_rows[0].step_id if ready_rows else None)
    if result["failed_required_steps"]:
        _record_step_failed_finding(db, org, user_id, execution, step)
    _audit(db, org, user_id, "reliability.recovery_step.completed", "recovery_step_execution", step.id,
           {"execution_id": str(execution.id), "outcome": payload.outcome.value})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def _record_step_failed_finding(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution: RecoveryExecution, step: RecoveryStepExecution
) -> None:
    from app.models.reliability import ReliabilityFinding
    from app.models.enums import (
        ReliabilityFindingCategory,
        ReliabilityFindingSeverity,
        ReliabilityFindingSourceType,
        ReliabilityFindingTargetType,
        ReliabilityFindingType,
        ReliabilityFindingStatus,
    )
    from app.reliability.dependency_analysis import fingerprint

    fp = fingerprint("recovery_step_failed", "recovery_execution", str(execution.id))
    now = _now()
    existing = db.scalars(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org, ReliabilityFinding.fingerprint == fp
        )
    ).first()
    if existing is not None:
        return
    db.add(
        ReliabilityFinding(
            organization_id=org,
            fingerprint=fp,
            finding_type=ReliabilityFindingType.recovery_step_failed,
            category=ReliabilityFindingCategory.recovery,
            severity=ReliabilityFindingSeverity.high,
            severity_rationale="Required recovery step failed during execution",
            title=f"Recovery step failed: {step.step_name}",
            summary="A required recovery step failed during recovery execution.",
            target_type=ReliabilityFindingTargetType.recovery_execution,
            target_ref=str(execution.id),
            service_id=None,
            source_type=ReliabilityFindingSourceType.recovery,
            source_id=execution.id,
            status=ReliabilityFindingStatus.open,
            first_seen_at=now,
            last_seen_at=now,
            occurrence_count=1,
            evidence={
                "execution_id": str(execution.id),
                "step_execution_id": str(step.id),
                "step_name": step.step_name,
                "notes": step.notes,
                "evidence": _jsonable(step.evidence or {}),
            },
            data_gaps=[],
        )
    )


def step_id_ref(step: RecoveryStepExecution) -> str:
    return str(step.id)


def _compute_objectives(execution: RecoveryExecution, consistent_point_at: datetime | None = None) -> None:
    now = execution.completed_at or _now()
    if execution.failure_declared_at:
        execution.rto_achieved_minutes = round(
            max((now - execution.failure_declared_at).total_seconds() / 60.0, 0.0), 2
        )
    if consistent_point_at:
        execution.rpo_achieved_minutes = round(
            max((now - consistent_point_at).total_seconds() / 60.0, 0.0), 2
        )
    if execution.rto_achieved_minutes is not None:
        execution.objective_met = (
            (execution.rto_target_minutes is None or execution.rto_achieved_minutes <= execution.rto_target_minutes)
            and (execution.rpo_achieved_minutes is None
                 or execution.rpo_target_minutes is None
                 or execution.rpo_achieved_minutes <= execution.rpo_target_minutes)
        )


def pause_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status != RecoveryExecutionStatus.in_progress:
        raise ConflictError("Only in-progress executions can be paused", details={"reason": "invalid_status_transition"})
    execution.status = RecoveryExecutionStatus.paused
    execution.paused_at = _now()
    execution.paused_reason = (getattr(payload, "reason", None) or "")[:300]
    _audit(db, org, user_id, "reliability.recovery_execution.paused", "recovery_execution", execution.id, {})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def resume_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status != RecoveryExecutionStatus.paused:
        raise ConflictError("Only paused executions can be resumed", details={"reason": "invalid_status_transition"})
    execution.status = RecoveryExecutionStatus.in_progress
    execution.paused_at = None
    execution.paused_reason = ""
    _audit(db, org, user_id, "reliability.recovery_execution.resumed", "recovery_execution", execution.id, {})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def complete_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status != RecoveryExecutionStatus.in_progress:
        raise ConflictError("Only in-progress executions can be completed", details={"reason": "invalid_status_transition"})
    rows = _step_rows(db, org, execution.id)
    unfinished = [r for r in rows if r.status not in (RecoveryStepStatus.completed, RecoveryStepStatus.skipped)]
    if unfinished:
        raise ConflictError(
            "Execution has unfinished steps",
            details={"reason": "steps_incomplete", "step_orders": [r.step_order for r in unfinished]},
        )
    execution.status = RecoveryExecutionStatus.completed
    execution.completed_at = _now()
    if payload.notes:
        execution.notes = payload.notes
    _compute_objectives(execution, payload.consistent_point_at)
    _audit(db, org, user_id, "reliability.recovery_execution.completed", "recovery_execution", execution.id, {})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)


def abort_execution(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, execution_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    execution = _lock_execution(db, org, execution_id)
    if execution.status in (
        RecoveryExecutionStatus.completed,
        RecoveryExecutionStatus.failed,
        RecoveryExecutionStatus.aborted,
    ):
        raise ConflictError("Execution is already terminal", details={"reason": "invalid_status_transition"})
    execution.status = RecoveryExecutionStatus.aborted
    execution.abort_reason = payload.reason
    execution.completed_at = _now()
    _audit(db, org, user_id, "reliability.recovery_execution.aborted", "recovery_execution", execution.id,
           {"reason": payload.reason})
    db.commit()
    db.refresh(execution)
    return _execution_detail(db, org, execution)
