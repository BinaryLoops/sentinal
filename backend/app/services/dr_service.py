"""Milestone 16 P4: disaster recovery plans and recovery drills."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.models.reliability import (
    DRPlan,
    DRPlanService,
    DRPlanVersion,
    RecoveryDrill,
    ServiceReliabilityProfile,
)
from app.models.enums import (
    DRPlanStatus,
    DrillStatus,
    DrillType,
    RecoveryPattern,
)
from app.models.service import Service
from app.services.reliability_service import _audit, _check_replay, _idempotency, _jsonable, _now, _org, _page

DEFAULT_REVIEW_DUE_DAYS = 180
ACTIVE_DRILL_STATUSES = (DrillStatus.scheduled, DrillStatus.in_progress)


def _get_plan(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> DRPlan:
    row = db.get(DRPlan, plan_id)
    if row is None or row.organization_id != org:
        raise NotFoundError("DR plan not found")
    return row


def _get_drill(db: Session, org: uuid.UUID, drill_id: uuid.UUID) -> RecoveryDrill:
    row = db.get(RecoveryDrill, drill_id)
    if row is None or row.organization_id != org:
        raise NotFoundError("Drill not found")
    return row


def _validate_services(db: Session, org: uuid.UUID, service_ids: list[uuid.UUID]) -> None:
    ids = list(dict.fromkeys(service_ids))
    found = set(
        db.scalars(
            select(Service.id).where(Service.organization_id == org, Service.id.in_(ids))
        ).all()
    )
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise UnprocessableError(
            "Unknown service in service_ids",
            details={"reason": "unknown_service", "service_ids": missing},
        )


def _service_map(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        select(DRPlanService, Service)
        .join(Service, Service.id == DRPlanService.service_id)
        .where(DRPlanService.dr_plan_id == plan_id, DRPlanService.organization_id == org)
        .order_by(Service.name)
    ).all()
    return [
        {
            "service_id": link.service_id,
            "name": service.name,
            "tier": getattr(service, "tier", None),
            "role_in_plan": link.role_in_plan,
        }
        for link, service in rows
    ]


def _drills_for_plan(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> list[RecoveryDrill]:
    return list(
        db.scalars(
            select(RecoveryDrill)
            .where(RecoveryDrill.organization_id == org, RecoveryDrill.dr_plan_id == plan_id)
            .order_by(RecoveryDrill.created_at.desc())
        ).all()
    )


def _drill_dict(
    drill: RecoveryDrill, plan: DRPlan | None = None
) -> dict[str, Any]:
    counts = (
        drill.dr_plan_id is not None
        and plan is not None
        and plan.status == DRPlanStatus.approved
        and drill.status in (DrillStatus.passed, DrillStatus.failed, DrillStatus.inconclusive)
    )
    return {
        "id": drill.id,
        "dr_plan_id": drill.dr_plan_id,
        "dr_plan_version_id": drill.dr_plan_version_id,
        "service_id": drill.service_id,
        "drill_type": drill.drill_type,
        "title": drill.title,
        "status": drill.status,
        "simulated": bool(drill.simulated),
        "scenario": _jsonable(drill.scenario or {}),
        "scheduled_for": drill.scheduled_for,
        "started_at": drill.started_at,
        "completed_at": drill.completed_at,
        "rto_target_minutes": drill.rto_target_minutes,
        "rpo_target_minutes": drill.rpo_target_minutes,
        "rto_achieved_minutes": drill.rto_achieved_minutes,
        "rpo_achieved_minutes": drill.rpo_achieved_minutes,
        "objective_met": drill.objective_met,
        "measured_by": drill.measured_by,
        "outcome_reason": drill.outcome_reason,
        "observations": drill.observations,
        "evidence": _jsonable(drill.evidence or {}),
        "performed_by": drill.performed_by,
        "counts_toward_readiness": counts,
        "created_at": drill.created_at,
        "updated_at": drill.updated_at,
    }


def plan_readiness(db: Session, org: uuid.UUID, plan: DRPlan) -> dict[str, Any]:
    gaps: list[dict[str, Any]] = []
    services = _service_map(db, org, plan.id)
    service_ids = [s["service_id"] for s in services]
    profiles = {
        p.service_id: p
        for p in db.scalars(
            select(ServiceReliabilityProfile).where(
                ServiceReliabilityProfile.organization_id == org,
                ServiceReliabilityProfile.service_id.in_(service_ids),
            )
        ).all()
    }
    if plan.status != DRPlanStatus.approved:
        gaps.append(
            {
                "finding_type": "dr_plan_not_approved",
                "severity": "high",
                "service_id": None,
                "message": "DR plan is not approved",
            }
        )
    if plan.approved_version_id is None:
        gaps.append(
            {
                "finding_type": "dr_plan_without_version",
                "severity": "high",
                "service_id": None,
                "message": "DR plan has no approved version snapshot",
            }
        )
    for svc in services:
        profile = profiles.get(svc["service_id"])
        if profile is None:
            gaps.append(
                {
                    "finding_type": "service_without_profile",
                    "severity": "medium",
                    "service_id": svc["service_id"],
                    "message": f"Service {svc['name']} has no reliability profile",
                }
            )
            continue
        if profile.rto_minutes is not None and profile.rto_minutes > plan.rto_minutes:
            gaps.append(
                {
                    "finding_type": "rto_mismatch",
                    "severity": "medium",
                    "service_id": svc["service_id"],
                    "message": f"Service {svc['name']} RTO exceeds plan RTO",
                }
            )
        if profile.rpo_minutes is not None and profile.rpo_minutes > plan.rpo_minutes:
            gaps.append(
                {
                    "finding_type": "rpo_mismatch",
                    "severity": "medium",
                    "service_id": svc["service_id"],
                    "message": f"Service {svc['name']} RPO exceeds plan RPO",
                }
            )
    if plan.review_due_at is not None and plan.review_due_at < _now():
        gaps.append(
            {
                "finding_type": "dr_plan_review_overdue",
                "severity": "medium",
                "service_id": None,
                "message": "DR plan review is overdue",
            }
        )
    drills = _drills_for_plan(db, org, plan.id)
    completed = [d for d in drills if d.status in (DrillStatus.passed, DrillStatus.failed, DrillStatus.inconclusive)]
    last = completed[0] if completed else None
    cadence = timedelta(days=max(plan.drill_cadence_days or 90, 1))
    if last is None:
        gaps.append(
            {
                "finding_type": "drill_missing",
                "severity": "high",
                "service_id": None,
                "message": "No completed drill for this DR plan",
            }
        )
    else:
        last_at = last.completed_at or last.updated_at
        if last_at is not None and last_at + cadence < _now():
            gaps.append(
                {
                    "finding_type": "drill_overdue",
                    "severity": "medium",
                    "service_id": None,
                    "message": "Last drill is older than the drill cadence",
                }
            )
        if last.status != DrillStatus.passed or last.objective_met is not True:
            gaps.append(
                {
                    "finding_type": "last_drill_failed_objective",
                    "severity": "medium",
                    "service_id": None,
                    "message": "Last drill did not pass or meet its objectives",
                }
            )
    severities = {g["severity"] for g in gaps}
    if plan.status != DRPlanStatus.approved or "high" in severities:
        level = "not_ready"
    elif gaps:
        level = "ready_with_gaps"
    else:
        level = "ready"
    return {"level": level, "gaps": gaps}


def plan_detail(db: Session, org: uuid.UUID, plan: DRPlan) -> dict[str, Any]:
    drills = _drills_for_plan(db, org, plan.id)
    return {
        "id": plan.id,
        "name": plan.name,
        "description": plan.description,
        "status": plan.status,
        "recovery_pattern": plan.recovery_pattern,
        "primary_site": plan.primary_site,
        "recovery_site": plan.recovery_site,
        "rto_minutes": plan.rto_minutes,
        "rpo_minutes": plan.rpo_minutes,
        "activation_criteria": plan.activation_criteria,
        "runbook_summary": plan.runbook_summary,
        "external_dependencies": _jsonable(plan.external_dependencies or []),
        "owner": plan.owner,
        "version": plan.version,
        "drill_cadence_days": plan.drill_cadence_days,
        "approved_version_id": plan.approved_version_id,
        "author_id": plan.author_id,
        "approved_by": plan.approved_by,
        "approved_at": plan.approved_at,
        "review_due_at": plan.review_due_at,
        "last_drill_at": plan.last_drill_at,
        "retired_at": plan.retired_at,
        "services": _service_map(db, org, plan.id),
        "readiness": plan_readiness(db, org, plan),
        "latest_drills": [_drill_dict(d, plan) for d in drills[:5]],
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


def _plan_snapshot(db: Session, org: uuid.UUID, plan: DRPlan) -> dict[str, Any]:
    return {
        "plan": {
            "id": str(plan.id),
            "name": plan.name,
            "description": plan.description,
            "recovery_pattern": _jsonable(plan.recovery_pattern),
            "primary_site": plan.primary_site,
            "recovery_site": plan.recovery_site,
            "rto_minutes": plan.rto_minutes,
            "rpo_minutes": plan.rpo_minutes,
            "activation_criteria": plan.activation_criteria,
            "runbook_summary": plan.runbook_summary,
            "external_dependencies": _jsonable(plan.external_dependencies or []),
            "owner": plan.owner,
            "version": plan.version,
            "drill_cadence_days": plan.drill_cadence_days,
        },
        "services": [
            {**s, "service_id": str(s["service_id"])} for s in _service_map(db, org, plan.id)
        ],
    }


def _apply_fields(plan: DRPlan, payload: Any) -> None:
    plan.name = payload.name.strip()
    plan.description = payload.description
    plan.recovery_pattern = payload.recovery_pattern
    plan.primary_site = payload.primary_site
    plan.recovery_site = payload.recovery_site
    plan.rto_minutes = payload.rto_minutes
    plan.rpo_minutes = payload.rpo_minutes
    plan.activation_criteria = payload.activation_criteria
    plan.runbook_summary = payload.runbook_summary
    plan.external_dependencies = [dict(d) for d in payload.external_dependencies]
    plan.owner = payload.owner
    plan.drill_cadence_days = payload.drill_cadence_days


def list_plans(
    db: Session,
    org: uuid.UUID,
    *,
    status: str | None = None,
    pattern: str | None = None,
    service_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(DRPlan).where(DRPlan.organization_id == org)
    if status:
        try:
            stmt = stmt.where(DRPlan.status == DRPlanStatus(status))
        except ValueError:
            raise BadRequestError("Invalid status filter", details={"reason": "invalid_status"})
    if pattern:
        try:
            stmt = stmt.where(DRPlan.recovery_pattern == RecoveryPattern(pattern))
        except ValueError:
            raise BadRequestError("Invalid pattern filter", details={"reason": "invalid_recovery_pattern"})
    if service_id is not None:
        stmt = stmt.where(
            DRPlan.id.in_(
                select(DRPlanService.dr_plan_id).where(
                    DRPlanService.organization_id == org, DRPlanService.service_id == service_id
                )
            )
        )
    if search:
        stmt = stmt.where(DRPlan.name.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(DRPlan.created_at.desc()).limit(limit).offset(offset)).all()
    return _page([plan_detail(db, org, p) for p in rows], int(total), limit, offset)


def create_plan(db: Session, org: uuid.UUID, user_id: uuid.UUID, payload: Any) -> dict[str, Any]:
    _validate_services(db, org, payload.service_ids)
    plan = DRPlan(
        organization_id=org,
        author_id=user_id,
        created_by=user_id,
        updated_by=user_id,
        status=DRPlanStatus.draft,
        version=1,
    )
    _apply_fields(plan, payload)
    db.add(plan)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("DR plan name already exists", details={"reason": "dr_plan_name_duplicate"})
    for sid in dict.fromkeys(payload.service_ids):
        db.add(DRPlanService(organization_id=org, dr_plan_id=plan.id, service_id=sid, role_in_plan=""))
    _audit(db, org, user_id, "reliability.dr_plan.created", "dr_plan", plan.id, {"name": plan.name})
    db.commit()
    db.refresh(plan)
    return plan_detail(db, org, plan)


def get_plan(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> dict[str, Any]:
    return plan_detail(db, org, _get_plan(db, org, plan_id))


def update_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    if plan.status == DRPlanStatus.retired:
        raise ConflictError("Retired DR plans cannot be edited", details={"reason": "dr_plan_retired"})
    if payload.expected_version != plan.version:
        raise ConflictError("DR plan version does not match", details={"reason": "version_conflict"})
    _validate_services(db, org, payload.service_ids)
    _apply_fields(plan, payload)
    plan.updated_by = user_id
    if plan.status == DRPlanStatus.approved:
        plan.status = DRPlanStatus.draft
        plan.version = plan.version + 1
    db.query(DRPlanService).filter(DRPlanService.dr_plan_id == plan.id).delete()
    for sid in dict.fromkeys(payload.service_ids):
        db.add(DRPlanService(organization_id=org, dr_plan_id=plan.id, service_id=sid, role_in_plan=""))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("DR plan name already exists", details={"reason": "dr_plan_name_duplicate"})
    _audit(db, org, user_id, "reliability.dr_plan.updated", "dr_plan", plan.id, {"version": plan.version})
    db.commit()
    db.refresh(plan)
    return plan_detail(db, org, plan)


def submit_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    if plan.status == DRPlanStatus.retired:
        raise ConflictError("Retired DR plans cannot be submitted", details={"reason": "dr_plan_retired"})
    plan.status = DRPlanStatus.in_review
    plan.updated_by = user_id
    _audit(db, org, user_id, "reliability.dr_plan.submitted", "dr_plan", plan.id, {"version": plan.version})
    db.commit()
    db.refresh(plan)
    return plan_detail(db, org, plan)


def approve_plan(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    header_key: str | None,
    change_summary: str = "",
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    if plan.author_id is not None and plan.author_id == user_id:
        raise ConflictError(
            "The plan author cannot approve their own plan",
            details={"reason": "separation_of_duties"},
        )
    if plan.status not in (DRPlanStatus.in_review, DRPlanStatus.approved):
        raise ConflictError(
            "DR plan must be in review before approval",
            details={"reason": "invalid_status_transition"},
        )
    now = _now()
    version = DRPlanVersion(
        organization_id=org,
        dr_plan_id=plan.id,
        version=plan.version,
        snapshot=_plan_snapshot(db, org, plan),
        change_summary=change_summary,
        submitted_by=plan.author_id,
        approved_by=user_id,
        approved_at=now,
    )
    db.add(version)
    db.flush()
    plan.approved_version_id = version.id
    plan.approved_by = user_id
    plan.approved_at = now
    plan.review_due_at = now + timedelta(days=DEFAULT_REVIEW_DUE_DAYS)
    plan.status = DRPlanStatus.approved
    plan.updated_by = user_id
    _audit(db, org, user_id, "reliability.dr_plan.approved", "dr_plan", plan.id, {"version": plan.version})
    db.commit()
    db.refresh(plan)
    return plan_detail(db, org, plan)


def retire_plan(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, plan_id: uuid.UUID, *, reason: str | None = None
) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    plan.status = DRPlanStatus.retired
    plan.retired_at = _now()
    plan.updated_by = user_id
    _audit(db, org, user_id, "reliability.dr_plan.retired", "dr_plan", plan.id, {"reason": reason or ""})
    db.commit()
    db.refresh(plan)
    return plan_detail(db, org, plan)


def list_versions(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> list[dict[str, Any]]:
    _get_plan(db, org, plan_id)
    rows = db.scalars(
        select(DRPlanVersion)
        .where(DRPlanVersion.organization_id == org, DRPlanVersion.dr_plan_id == plan_id)
        .order_by(DRPlanVersion.version.desc())
    ).all()
    return [
        {
            "id": v.id,
            "dr_plan_id": v.dr_plan_id,
            "version": v.version,
            "snapshot": _jsonable(v.snapshot or {}),
            "change_summary": v.change_summary,
            "submitted_by": v.submitted_by,
            "approved_by": v.approved_by,
            "approved_at": v.approved_at,
            "created_at": v.created_at,
        }
        for v in rows
    ]


def get_readiness(db: Session, org: uuid.UUID, plan_id: uuid.UUID) -> dict[str, Any]:
    plan = _get_plan(db, org, plan_id)
    return plan_readiness(db, org, plan)


def get_plan_version(db: Session, org: uuid.UUID, plan_id: uuid.UUID, version_id: uuid.UUID) -> dict[str, Any]:
    _get_plan(db, org, plan_id)
    v = db.get(DRPlanVersion, version_id)
    if v is None or v.organization_id != org or v.dr_plan_id != plan_id:
        raise NotFoundError("DR plan version not found")
    return {
        "id": v.id,
        "dr_plan_id": v.dr_plan_id,
        "version": v.version,
        "snapshot": _jsonable(v.snapshot or {}),
        "change_summary": v.change_summary,
        "submitted_by": v.submitted_by,
        "approved_by": v.approved_by,
        "approved_at": v.approved_at,
        "created_at": v.created_at,
    }


def list_drills(
    db: Session,
    org: uuid.UUID,
    *,
    dr_plan_id: uuid.UUID | None = None,
    service_id: uuid.UUID | None = None,
    status: str | None = None,
    drill_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(RecoveryDrill).where(RecoveryDrill.organization_id == org)
    if dr_plan_id is not None:
        stmt = stmt.where(RecoveryDrill.dr_plan_id == dr_plan_id)
    if service_id is not None:
        stmt = stmt.where(RecoveryDrill.service_id == service_id)
    if status:
        try:
            stmt = stmt.where(RecoveryDrill.status == DrillStatus(status))
        except ValueError:
            raise BadRequestError("Invalid status filter", details={"reason": "invalid_status"})
    if drill_type:
        try:
            stmt = stmt.where(RecoveryDrill.drill_type == DrillType(drill_type))
        except ValueError:
            raise BadRequestError("Invalid drill type filter", details={"reason": "invalid_drill_type"})
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(RecoveryDrill.created_at.desc()).limit(limit).offset(offset)).all()
    plans = {
        p.id: p
        for p in db.scalars(select(DRPlan).where(DRPlan.organization_id == org)).all()
    }
    return _page(
        [_drill_dict(d, plans.get(d.dr_plan_id) if d.dr_plan_id else None) for d in rows],
        int(total),
        limit,
        offset,
    )


def get_drill(db: Session, org: uuid.UUID, drill_id: uuid.UUID) -> dict[str, Any]:
    drill = _get_drill(db, org, drill_id)
    plan = db.get(DRPlan, drill.dr_plan_id) if drill.dr_plan_id else None
    return _drill_dict(drill, plan)


def create_drill(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, payload: Any
) -> dict[str, Any]:
    plan = None
    if payload.dr_plan_id is not None:
        plan = _get_plan(db, org, payload.dr_plan_id)
    if payload.service_id is not None:
        svc = db.get(Service, payload.service_id)
        if svc is None or svc.organization_id != org:
            raise UnprocessableError("Unknown service", details={"reason": "unknown_service"})
    if payload.drill_type == DrillType.failover_simulation and not payload.scenario:
        raise BadRequestError(
            "failover_simulation requires a scenario", details={"reason": "scenario_required"}
        )
    drill = RecoveryDrill(
        organization_id=org,
        dr_plan_id=payload.dr_plan_id,
        service_id=payload.service_id,
        drill_type=payload.drill_type,
        title=payload.title,
        status=DrillStatus.scheduled,
        simulated=payload.drill_type == DrillType.failover_simulation,
        scenario=dict(payload.scenario or {}),
        scheduled_for=payload.scheduled_for,
        observations=payload.notes or "",
        evidence={},
        rto_target_minutes=plan.rto_minutes if plan else None,
        rpo_target_minutes=plan.rpo_minutes if plan else None,
        created_by=user_id,
    )
    db.add(drill)
    db.flush()
    _audit(db, org, user_id, "reliability.drill.created", "recovery_drill", drill.id, {"title": drill.title})
    db.commit()
    db.refresh(drill)
    return _drill_dict(drill, plan)


def start_drill(
    db: Session, org: uuid.UUID, user_id: uuid.UUID, drill_id: uuid.UUID, *, header_key: str | None
) -> dict[str, Any]:
    drill = _get_drill(db, org, drill_id)
    if drill.status != DrillStatus.scheduled:
        raise ConflictError(
            "Only scheduled drills can be started", details={"reason": "invalid_status_transition"}
        )
    drill.status = DrillStatus.in_progress
    drill.started_at = _now()
    drill.performed_by = user_id
    if drill.drill_type == DrillType.failover_simulation:
        drill.simulated = True
        evidence = dict(drill.evidence or {})
        evidence["simulated"] = True
        evidence["disclaimer"] = "Simulation only; no real fault was injected."
        drill.evidence = evidence
    _audit(db, org, user_id, "reliability.drill.started", "recovery_drill", drill.id, {})
    db.commit()
    db.refresh(drill)
    plan = db.get(DRPlan, drill.dr_plan_id) if drill.dr_plan_id else None
    return _drill_dict(drill, plan)


def _drill_metrics(drill: RecoveryDrill, payload: Any) -> tuple[float | None, float | None]:
    completed = payload.completed_at or _now()
    rto = None
    rpo = None
    if payload.failure_declared_at and completed:
        rto = round(max((completed - payload.failure_declared_at).total_seconds() / 60.0, 0.0), 2)
    if payload.consistent_point_at and completed:
        rpo = round(max((completed - payload.consistent_point_at).total_seconds() / 60.0, 0.0), 2)
    return rto, rpo


def complete_drill(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID,
    drill_id: uuid.UUID,
    payload: Any,
    *,
    header_key: str | None,
) -> dict[str, Any]:
    drill = _get_drill(db, org, drill_id)
    plan = db.get(DRPlan, drill.dr_plan_id) if drill.dr_plan_id else None
    if drill.status not in (DrillStatus.in_progress, DrillStatus.scheduled):
        raise ConflictError(
            "Drill cannot be completed from its current status",
            details={"reason": "invalid_status_transition"},
        )
    if payload.status not in (DrillStatus.passed, DrillStatus.failed, DrillStatus.inconclusive):
        raise BadRequestError("Invalid completion status", details={"reason": "invalid_status"})
    drill.status = payload.status
    drill.started_at = payload.started_at or drill.started_at
    drill.completed_at = payload.completed_at or _now()
    drill.observations = payload.observations if payload.observations is not None else drill.observations
    drill.evidence = dict(payload.evidence or {})
    drill.performed_by = user_id
    rto, rpo = _drill_metrics(drill, payload)
    drill.rto_achieved_minutes = rto
    drill.rpo_achieved_minutes = rpo
    drill.measured_by = "simulation" if drill.simulated else "operator_reported"
    if rto is not None and rpo is not None:
        drill.objective_met = (
            payload.status == DrillStatus.passed
            and (drill.rto_target_minutes is None or rto <= drill.rto_target_minutes)
            and (drill.rpo_target_minutes is None or rpo <= drill.rpo_target_minutes)
        )
    elif payload.status == DrillStatus.passed and drill.rto_target_minutes is None:
        drill.objective_met = True
    else:
        drill.objective_met = False
    drill.outcome_reason = payload.observations or ""
    if plan is not None:
        plan.last_drill_at = drill.completed_at
    _audit(db, org, user_id, "reliability.drill.completed", "recovery_drill", drill.id, {"status": drill.status})
    db.commit()
    db.refresh(drill)
    return _drill_dict(drill, plan)


def cancel_drill(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID,
    drill_id: uuid.UUID,
    payload: Any,
    *,
    header_key: str | None,
) -> dict[str, Any]:
    drill = _get_drill(db, org, drill_id)
    if drill.status not in ACTIVE_DRILL_STATUSES:
        raise ConflictError(
            "Only scheduled or in-progress drills can be cancelled",
            details={"reason": "invalid_status_transition"},
        )
    drill.status = DrillStatus.cancelled
    drill.completed_at = _now()
    drill.outcome_reason = payload.reason or ""
    _audit(db, org, user_id, "reliability.drill.cancelled", "recovery_drill", drill.id, {"reason": payload.reason or ""})
    db.commit()
    db.refresh(drill)
    plan = db.get(DRPlan, drill.dr_plan_id) if drill.dr_plan_id else None
    return _drill_dict(drill, plan)
