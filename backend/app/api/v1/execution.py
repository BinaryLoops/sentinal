from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.execution import adapters
from app.execution.service import (
    cancel_execution_run,
    create_execution_run,
    recover_execution_runs,
)
from app.execution.rollback import request_rollback
from app.models.enums import ExecutionRunStatus, InfrastructureAdapterType
from app.models.execution import ExecutionLog, ExecutionRun, InfrastructureBinding
from app.models.remediation import RemediationAuditLog, RemediationPlan
from app.models.service import Service
from app.models.user import User
from app.schemas.common import Page
from app.schemas.execution import (
    ExecutionCancelRequest,
    ExecutionLogRead,
    ExecutionRollbackRequest,
    ExecutionRunCreate,
    ExecutionRunRead,
    InfrastructureBindingCreate,
    InfrastructureBindingRead,
    InfrastructureBindingUpdate,
)
from app.schemas.remediation import RemediationAuditRead
from app.security.permissions import Permission, has_permission

router = APIRouter(prefix="/execution", tags=["execution"])


def _require_admin(actor: User, action: str) -> None:
    if not has_permission(actor, Permission.EXECUTION_ADMIN):
        raise ForbiddenError(f"Only administrators can {action}.")


def _run_read(db: Session, run: ExecutionRun) -> ExecutionRunRead:
    data = ExecutionRunRead.model_validate(run)
    plan = db.get(RemediationPlan, run.plan_id)
    data.plan_reference = plan.reference if plan is not None else None
    data.steps = sorted(data.steps, key=lambda s: s.sequence)
    data.logs = sorted(data.logs, key=lambda entry: entry.created_at)
    return data


def _validate_binding_payload(
    db: Session,
    adapter_type: InfrastructureAdapterType,
    payload: dict[str, Any],
) -> None:
    url = payload.get("endpoint_url")
    if url is not None:
        try:
            payload["endpoint_url"] = adapters.validate_endpoint_url(adapter_type, url)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc
    ops = payload.get("allowed_operations")
    supported = adapters.SUPPORTED_OPS_BY_ADAPTER.get(adapter_type.value, ())
    if ops:
        unknown = [op for op in ops if op not in supported]
        if unknown:
            raise BadRequestError(
                f"Operations not supported by the {adapter_type.value} adapter: {', '.join(unknown)}. Allowed: {', '.join(supported)}."
            )
        deduped = list(dict.fromkeys(ops))
        payload["allowed_operations"] = deduped
    target_kind = payload.get("target_kind")
    if adapter_type == InfrastructureAdapterType.docker_engine:
        if target_kind and target_kind != "container":
            raise BadRequestError("docker_engine bindings must target containers (target_kind='container').")
        ref = payload.get("resource_ref")
        if ref and not adapters.CONTAINER_REF_RE.fullmatch(ref):
            raise BadRequestError("resource_ref must be a plain container name or id (letters, digits, '_', '.', '-').")
        if payload.get("service_id"):
            raise BadRequestError("docker_engine bindings cannot be attached to a service record.")
    else:
        if target_kind == "container":
            raise BadRequestError("http_service bindings target services, not containers.")
        service_id = payload.get("service_id")
        if service_id is not None and db.get(Service, service_id) is None:
            raise BadRequestError("service_id does not reference an existing service.")


@router.get("/bindings", response_model=list[InfrastructureBindingRead], summary="List infrastructure bindings")
def list_bindings(db: DbSession, current_user: CurrentUser):
    return list(db.scalars(select(InfrastructureBinding).order_by(InfrastructureBinding.name)))


@router.post(
    "/bindings",
    response_model=InfrastructureBindingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register an infrastructure binding (admin)",
)
def create_binding(payload: InfrastructureBindingCreate, db: DbSession, current_user: CurrentUser):
    _require_admin(current_user, "register infrastructure bindings")
    data = payload.model_dump()
    data["endpoint_url"] = payload.endpoint_url.strip()
    _validate_binding_payload(db, payload.adapter_type, data)
    existing = db.scalar(select(InfrastructureBinding).where(InfrastructureBinding.name == data["name"]))
    if existing is not None:
        raise ConflictError(f"A binding named '{data['name']}' already exists.")
    binding = InfrastructureBinding(**data, created_by=current_user.id, updated_by=current_user.id)
    db.add(binding)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("A binding with this name or target already exists.") from exc
    db.refresh(binding)
    return binding


@router.patch("/bindings/{binding_id}", response_model=InfrastructureBindingRead, summary="Update an infrastructure binding (admin)")
def update_binding(
    binding_id: uuid.UUID,
    payload: InfrastructureBindingUpdate,
    db: DbSession,
    current_user: CurrentUser,
):
    _require_admin(current_user, "update infrastructure bindings")
    binding = db.get(InfrastructureBinding, binding_id)
    if binding is None:
        raise NotFoundError("Infrastructure binding not found")
    data = {key: value for key, value in payload.model_dump(exclude_unset=True).items() if value is not None or key in ("token_env",)}
    merged = {
        "endpoint_url": binding.endpoint_url,
        "allowed_operations": binding.allowed_operations,
        "target_kind": binding.target_kind,
        "resource_ref": binding.resource_ref,
        "service_id": binding.service_id,
        **data,
    }
    _validate_binding_payload(db, binding.adapter_type, merged)
    if "name" in data:
        clash = db.scalar(
            select(InfrastructureBinding).where(
                InfrastructureBinding.name == data["name"], InfrastructureBinding.id != binding.id
            )
        )
        if clash is not None:
            raise ConflictError(f"A binding named '{data['name']}' already exists.")
    for key, value in data.items():
        setattr(binding, key, value)
    binding.updated_by = current_user.id
    db.commit()
    db.refresh(binding)
    return binding


@router.post(
    "/plans/{plan_id}/runs",
    response_model=ExecutionRunRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request controlled execution of an approved remediation plan",
)
def create_run(
    plan_id: uuid.UUID,
    payload: ExecutionRunCreate,
    db: DbSession,
    current_user: CurrentUser,
):
    run = create_execution_run(
        db,
        plan_id,
        current_user,
        idempotency_key=payload.idempotency_key,
        timeout_seconds=payload.timeout_seconds,
    )
    return _run_read(db, run)


@router.get("/runs", response_model=Page[ExecutionRunRead], summary="List execution runs")
def list_runs(
    db: DbSession,
    current_user: CurrentUser,
    status_filter: ExecutionRunStatus | None = Query(default=None, alias="status"),
    incident_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    base = select(ExecutionRun)
    count_stmt = select(func.count()).select_from(ExecutionRun)
    if status_filter is not None:
        base = base.where(ExecutionRun.status == status_filter)
        count_stmt = count_stmt.where(ExecutionRun.status == status_filter)
    if incident_id is not None:
        base = base.where(ExecutionRun.incident_id == incident_id)
        count_stmt = count_stmt.where(ExecutionRun.incident_id == incident_id)
    if plan_id is not None:
        base = base.where(ExecutionRun.plan_id == plan_id)
        count_stmt = count_stmt.where(ExecutionRun.plan_id == plan_id)
    total = int(db.scalar(count_stmt) or 0)
    runs = list(db.scalars(base.order_by(ExecutionRun.number.desc()).limit(limit).offset(offset)))
    return Page(items=[_run_read(db, run) for run in runs], total=total, limit=limit, offset=offset)


@router.get("/incidents/{incident_id}/runs", response_model=list[ExecutionRunRead], summary="Execution runs for an incident")
def incident_runs(incident_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    from app.execution.common import load_run

    ids = list(
        db.scalars(
            select(ExecutionRun.id).where(ExecutionRun.incident_id == incident_id).order_by(ExecutionRun.number.desc())
        )
    )
    return [_run_read(db, load_run(db, run_id)) for run_id in ids]


@router.get("/runs/{run_id}", response_model=ExecutionRunRead, summary="Get an execution run with steps, logs and verification")
def get_run(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    from app.execution.common import load_run

    return _run_read(db, load_run(db, run_id))


@router.get("/runs/{run_id}/logs", response_model=list[ExecutionLogRead], summary="Execution log for a run")
def run_logs(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    from app.execution.common import load_run

    run = load_run(db, run_id)
    return sorted(run.logs, key=lambda entry: entry.created_at)


@router.get("/runs/{run_id}/audit", response_model=list[RemediationAuditRead], summary="Audit trail for an execution run")
def run_audit(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    from app.execution.common import load_run

    run = load_run(db, run_id)
    entries = list(
        db.scalars(
            select(RemediationAuditLog)
            .where(
                (RemediationAuditLog.entity_id == run.id) | (RemediationAuditLog.plan_id == run.plan_id)
            )
            .order_by(RemediationAuditLog.created_at.asc())
        )
    )
    return entries


@router.post("/runs/{run_id}/cancel", response_model=ExecutionRunRead, summary="Cancel a pending or running execution")
def cancel_run(
    run_id: uuid.UUID,
    payload: ExecutionCancelRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    run = cancel_execution_run(db, run_id, current_user, note=payload.note)
    return _run_read(db, run)


@router.post("/runs/{run_id}/rollback", response_model=ExecutionRunRead, summary="Roll back an execution using its verified rollback contract")
def rollback_run(
    run_id: uuid.UUID,
    payload: ExecutionRollbackRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    run = request_rollback(db, run_id, current_user, note=payload.note)
    return _run_read(db, run)


@router.post("/runs/{run_id}/recover", response_model=ExecutionRunRead, summary="Resume a run after worker loss (admin)")
def recover_run(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _require_admin(current_user, "recover execution runs")
    resumed = recover_execution_runs(db, run_id=run_id, worker=f"recover:{current_user.email}")
    if not resumed:
        from app.execution.common import load_run

        run = load_run(db, run_id)
        if run.status in (ExecutionRunStatus.succeeded, ExecutionRunStatus.failed, ExecutionRunStatus.rolled_back, ExecutionRunStatus.cancelled, ExecutionRunStatus.timed_out):
            return _run_read(db, run)
        raise ConflictError("Execution run lease is still held by an active worker; recovery not started.")
    return _run_read(db, resumed[0])


@router.post("/recover", response_model=list[ExecutionRunRead], summary="Recover all execution runs with expired worker leases (admin)")
def recover_all(db: DbSession, current_user: CurrentUser):
    _require_admin(current_user, "recover execution runs")
    resumed = recover_execution_runs(db, worker=f"recover:{current_user.email}")
    return [_run_read(db, run) for run in resumed]
