from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import BadRequestError, NotFoundError
from app.models.enums import RemediationPlanStatus, RemediationRiskLevel
from app.models.service import Service
from app.remediation import service as remediation
from app.remediation.catalog import catalog_description
from app.schemas.common import Page
from app.schemas.remediation import (
    ConfigChangeCreate,
    ConfigChangeRead,
    ConfigSnapshotCreate,
    ConfigSnapshotRead,
    DecisionRequest,
    ExecuteRequest,
    PlanGenerateRequest,
    RemediationAuditRead,
    RemediationPlanRead,
    RemediationPolicyCreate,
    RemediationPolicyRead,
    RemediationPolicyUpdate,
)

router = APIRouter(prefix="/remediation", tags=["remediation"])


@router.get("/actions", summary="List the controlled remediation action catalog")
def list_actions(current_user: CurrentUser) -> list[dict]:
    return catalog_description()


@router.get("/policies", response_model=list[RemediationPolicyRead], summary="List remediation policies")
def list_policies(db: DbSession, current_user: CurrentUser):
    return remediation.list_policies(db)


@router.post(
    "/policies",
    response_model=RemediationPolicyRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a remediation policy (admin)",
)
def create_policy(payload: RemediationPolicyCreate, db: DbSession, current_user: CurrentUser):
    return remediation.create_policy(db, payload.model_dump(exclude_unset=True, exclude_none=True), current_user)


@router.patch("/policies/{policy_id}", response_model=RemediationPolicyRead, summary="Update a remediation policy (admin)")
def update_policy(
    policy_id: uuid.UUID,
    payload: RemediationPolicyUpdate,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.update_policy(db, policy_id, payload.model_dump(exclude_unset=True, exclude_none=True), current_user)


@router.post(
    "/incidents/{incident_id}/plans",
    response_model=RemediationPlanRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a remediation plan for an incident",
)
def generate_plan(
    incident_id: uuid.UUID,
    payload: PlanGenerateRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.generate_plan(
        db,
        incident_id,
        current_user,
        source=payload.source,
        idempotency_key=payload.idempotency_key,
    )


@router.get(
    "/incidents/{incident_id}/plans",
    response_model=Page[RemediationPlanRead],
    summary="List remediation plans for an incident",
)
def list_incident_plans(
    incident_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    risk_level: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return _list_plans(db, incident_id=incident_id, status=status_filter, risk_level=risk_level, limit=limit, offset=offset)


@router.get("/plans", response_model=Page[RemediationPlanRead], summary="List remediation plans")
def list_plans(
    db: DbSession,
    current_user: CurrentUser,
    incident_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    risk_level: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return _list_plans(db, incident_id=incident_id, status=status_filter, risk_level=risk_level, limit=limit, offset=offset)


def _list_plans(
    db: DbSession,
    *,
    incident_id: uuid.UUID | None,
    status: str | None,
    risk_level: str | None,
    limit: int,
    offset: int,
) -> dict:
    if status is not None:
        try:
            RemediationPlanStatus(status)
        except ValueError as exc:
            raise BadRequestError("Invalid plan status filter.") from exc
    if risk_level is not None:
        try:
            RemediationRiskLevel(risk_level)
        except ValueError as exc:
            raise BadRequestError("Invalid risk level filter.") from exc
    items, total = remediation.list_plans(
        db, incident_id=incident_id, status=status, risk_level=risk_level, limit=limit, offset=offset
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/plans/{plan_id}", response_model=RemediationPlanRead, summary="Get a remediation plan")
def get_plan(plan_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return remediation.load_plan(db, plan_id)


@router.post("/plans/{plan_id}/approve", response_model=RemediationPlanRead, summary="Approve a pending plan")
def approve_plan(
    plan_id: uuid.UUID,
    payload: DecisionRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.approve_plan(
        db, plan_id, current_user, note=payload.note, idempotency_key=payload.idempotency_key
    )


@router.post("/plans/{plan_id}/reject", response_model=RemediationPlanRead, summary="Reject a pending plan")
def reject_plan(
    plan_id: uuid.UUID,
    payload: DecisionRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.reject_plan(
        db, plan_id, current_user, note=payload.note, idempotency_key=payload.idempotency_key
    )


@router.post("/plans/{plan_id}/cancel", response_model=RemediationPlanRead, summary="Cancel a pending or approved plan")
def cancel_plan(
    plan_id: uuid.UUID,
    payload: DecisionRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.cancel_plan(
        db, plan_id, current_user, note=payload.note, idempotency_key=payload.idempotency_key
    )


@router.post("/plans/{plan_id}/execute", response_model=RemediationPlanRead, summary="Execute an approved plan (simulated)")
def execute_plan(
    plan_id: uuid.UUID,
    payload: ExecuteRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    return remediation.execute_plan(db, plan_id, current_user, idempotency_key=payload.idempotency_key)


@router.get("/plans/{plan_id}/audit", response_model=list[RemediationAuditRead], summary="Audit trail for a plan")
def plan_audit(plan_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    remediation.load_plan(db, plan_id)
    return remediation.plan_audit(db, plan_id)


@router.get("/audit", response_model=Page[RemediationAuditRead], summary="Global remediation audit log (admin)")
def global_audit(
    db: DbSession,
    current_user: CurrentUser,
    plan_id: uuid.UUID | None = None,
    incident_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    items, total = remediation.list_audit(
        db, actor=current_user, plan_id=plan_id, incident_id=incident_id, limit=limit, offset=offset
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def _service_or_404(db: DbSession, service_id: uuid.UUID) -> Service:
    service = db.get(Service, service_id)
    if service is None:
        raise NotFoundError("Service not found.")
    return service


@router.get(
    "/services/{service_id}/config-snapshots",
    response_model=list[ConfigSnapshotRead],
    summary="List known-good config snapshots for a service",
)
def list_config_snapshots(service_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _service_or_404(db, service_id)
    return remediation.list_config_snapshots(db, service_id)


@router.post(
    "/services/{service_id}/config-snapshots",
    response_model=ConfigSnapshotRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a known-good config snapshot (admin)",
)
def create_config_snapshot(
    service_id: uuid.UUID, payload: ConfigSnapshotCreate, db: DbSession, current_user: CurrentUser
):
    return remediation.register_config_snapshot(db, service_id, payload.model_dump(), current_user)


@router.get(
    "/services/{service_id}/config-changes",
    response_model=list[ConfigChangeRead],
    summary="List approved config changes for a service",
)
def list_config_changes(service_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _service_or_404(db, service_id)
    return remediation.list_config_changes(db, service_id)


@router.post(
    "/services/{service_id}/config-changes",
    response_model=ConfigChangeRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a pre-approved config change (admin)",
)
def create_config_change(
    service_id: uuid.UUID, payload: ConfigChangeCreate, db: DbSession, current_user: CurrentUser
):
    return remediation.register_config_change(db, service_id, payload.model_dump(), current_user)
