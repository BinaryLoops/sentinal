"""Milestone 16: reliability, resilience and recovery-readiness service layer."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.services.security_audit import SecurityAuditService
from app.models.enums import (
    ReliabilityAnalysisStatus,
    ReliabilityAnalysisType,
)
from app.models.reliability import (
    BackupPolicy,
    BackupRun,
    BackupVerification,
    RecoveryDrill,
    RecoveryExecution,
    RecoveryPlan,
    ReliabilityAnalysis,
    ReliabilityFinding,
    ReliabilityInsight,
    ResilienceExperiment,
    ResilienceScoreSnapshot,
    RestoreValidation,
    ServiceReliabilityProfile,
    ServiceReliabilityProfileVersion,
    ServiceResilienceControl,
)
from app.models.service import Service
from app.models.slo import SLO
from app.reliability import controls as control_engine
from app.reliability import dependency_analysis as dep_engine
from app.reliability import rto_rpo
from app.reliability import scoring
from app.reliability.constants import ANALYSIS_ENGINE_VERSION, OBJECTIVE_STALE_HOURS
from app.schemas.reliability import (
    AnalysisCreate,
    ControlUpsert,
    FindingCreate,
    FindingLinkIncidentRequest,
    FindingResolveRequest,
    FindingRiskAcceptRequest,
    ProfileCreate,
    ProfileUpdate,
    ScoreComputeRequest,
)
from app.services import reliability_serializers as ser
from app.twin.topology import build_twin_graph

_ENGINE_CONTROL_TYPE = {"bulkhead": "bulkhead_isolation"}

_MANUAL_CATEGORY = {
    "single_point_of_failure": "dependency",
    "unreplicated_data_store": "dependency",
    "shared_dependency": "dependency",
    "failure_domain_concentration": "dependency",
    "dependency_cycle": "dependency",
    "evidence_gap": "dependency",
    "unmonitored_service": "observability",
    "backup_coverage_gap": "backup",
    "backup_failed": "backup",
    "backup_missed": "backup",
    "backup_verification_failed": "backup",
    "verification_overdue": "backup",
    "rpo_exceeded": "recovery",
    "dr_plan_missing": "dr",
    "dr_plan_review_overdue": "dr",
    "dr_plan_rto_rpo_mismatch": "dr",
    "drill_overdue": "dr",
    "drill_failed": "dr",
    "drill_objective_missed": "recovery",
    "restore_validation_missing": "recovery",
    "restore_validation_failed": "recovery",
    "recovery_step_failed": "recovery",
    "rpo_exceeds_rto": "recovery",
    "resilience_control_gap": "runtime_resilience",
    "resilience_control_unknown": "runtime_resilience",
    "resilience_experiment_failed": "runtime_resilience",
    "resilience_experiment_aborted": "runtime_resilience",
    "rto_rpo_unmeasured": "recovery",
    "rto_rpo_objective_missed": "recovery",
    "recurring_recovery_failure": "recovery",
}

_ANALYSIS_FINDING_TYPES = {
    ReliabilityAnalysisType.spof: {"single_point_of_failure", "unreplicated_data_store", "evidence_gap"},
    ReliabilityAnalysisType.failure_domain: {"failure_domain_concentration", "dependency_cycle"},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ev(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    return value


def _page(items: list[Any], total: int, limit: int, offset: int) -> dict[str, Any]:
    return {"items": items, "total": int(total), "limit": limit, "offset": offset}


def _count(db: Session, stmt: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)


IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


def _idempotency(
    endpoint_function: str,
    header_key: str | None,
    body_key: str | None,
    payload: Any,
    *,
    required: bool = True,
) -> tuple[str | None, str | None]:
    raw = header_key if header_key not in (None, "") else body_key
    if raw is None:
        if required:
            raise UnprocessableError(
                "Idempotency-Key header is required",
                details={"reason": "idempotency_key_required"},
            )
        return None, None
    key = str(raw).strip()
    if not IDEMPOTENCY_KEY_RE.match(key):
        raise UnprocessableError(
            "Idempotency-Key must be 1-160 characters of [A-Za-z0-9_.:-]",
            details={"reason": "idempotency_key_invalid"},
        )
    if hasattr(payload, "model_dump"):
        body = payload.model_dump(mode="json", exclude={"idempotency_key"})
    elif isinstance(payload, dict):
        body = {k: v for k, v in payload.items() if k != "idempotency_key"}
    else:
        body = {}
    canonical = json.dumps(
        {"endpoint_function": endpoint_function, "body": body},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return key, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_replay(
    stored_key: str | None,
    stored_fp: str | None,
    key: str | None,
    fp: str | None,
    endpoint_function: str,
) -> bool:
    if stored_key is None or stored_key != key:
        return False
    if stored_fp is not None and stored_fp != fp:
        raise ConflictError(
            "Idempotency key was reused with a different request",
            details={"code": "idempotency_conflict", "endpoint_function": endpoint_function},
        )
    return True


def _audit(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    event_type: str,
    resource_type: str,
    resource_id: Any,
    details: dict[str, Any] | None = None,
) -> None:
    actor = SimpleNamespace(id=user_id, organization_id=org, email="", role="")
    SecurityAuditService(db).record(
        event_type=event_type,
        actor=actor,
        organization_id=org,
        resource_type=resource_type,
        resource_id=str(resource_id),
        details=details or {},
    )


def _org(db: Session) -> uuid.UUID:
    org = db.info.get("organization_id")
    if org is None:
        raise BadRequestError("Organization context is required")
    return org if isinstance(org, uuid.UUID) else uuid.UUID(str(org))


def _get_service(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> Service:
    service = db.scalar(select(Service).where(Service.organization_id == org, Service.id == service_id))
    if service is None:
        raise NotFoundError("Service not found")
    return service


def _get_profile(db: Session, org: uuid.UUID, profile_id: uuid.UUID) -> ServiceReliabilityProfile:
    profile = db.scalar(
        select(ServiceReliabilityProfile).where(
            ServiceReliabilityProfile.organization_id == org,
            ServiceReliabilityProfile.id == profile_id,
        )
    )
    if profile is None:
        raise NotFoundError("Reliability profile not found")
    return profile


def _get_finding(db: Session, org: uuid.UUID, finding_id: uuid.UUID) -> ReliabilityFinding:
    finding = db.scalar(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.id == finding_id,
        )
    )
    if finding is None:
        raise NotFoundError("Reliability finding not found")
    return finding


def _profile_snapshot(profile: ServiceReliabilityProfile) -> dict[str, Any]:
    return {
        "criticality": _ev(profile.criticality),
        "recovery_pattern": _ev(profile.recovery_pattern),
        "rto_minutes": profile.rto_minutes,
        "rpo_minutes": profile.rpo_minutes,
        "business_function": profile.business_function,
        "business_impact_description": profile.business_impact_description,
        "is_tier_default": bool(profile.is_tier_default),
        "slo_id": str(profile.slo_id) if profile.slo_id else None,
        "owner": profile.owner,
        "notes": profile.notes,
    }


def _add_version(
    db: Session,
    org: uuid.UUID,
    profile: ServiceReliabilityProfile,
    user_id: uuid.UUID | None,
    summary: str | None,
) -> None:
    db.add(
        ServiceReliabilityProfileVersion(
            organization_id=org,
            profile_id=profile.id,
            service_id=profile.service_id,
            version=profile.version,
            snapshot=_profile_snapshot(profile),
            changed_by=user_id,
            change_summary=summary,
        )
    )


def _profile_detail(db: Session, org: uuid.UUID, profile: ServiceReliabilityProfile) -> dict[str, Any]:
    names = ser.service_names(db, org, [profile.service_id])
    return ser.profile_dict(db, org, profile, name=names.get(profile.service_id), include_detail=True)


def list_profiles(
    db: Session,
    org: uuid.UUID,
    *,
    criticality: str | None = None,
    recovery_pattern: str | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(ServiceReliabilityProfile).where(ServiceReliabilityProfile.organization_id == org)
    if criticality:
        stmt = stmt.where(ServiceReliabilityProfile.criticality == criticality)
    if recovery_pattern:
        stmt = stmt.where(ServiceReliabilityProfile.recovery_pattern == recovery_pattern)
    if service_id:
        stmt = stmt.where(ServiceReliabilityProfile.service_id == service_id)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ServiceReliabilityProfile.criticality, ServiceReliabilityProfile.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    names = ser.service_names(db, org, [row.service_id for row in rows])
    items = [ser.profile_dict(db, org, row, name=names.get(row.service_id), include_detail=True) for row in rows]
    return _page(items, total, limit, offset)


def create_profile(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    payload: ProfileCreate,
    *,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("create_profile", idempotency_key, payload.idempotency_key, payload)
    replay = db.scalar(
        select(ServiceReliabilityProfile).where(
            ServiceReliabilityProfile.organization_id == org,
            ServiceReliabilityProfile.idempotency_key == key,
        )
    )
    if replay is not None and _check_replay(
        replay.idempotency_key, replay.idempotency_fingerprint, key, fp, "create_profile"
    ):
        return _profile_detail(db, org, replay), True
    _get_service(db, org, payload.service_id)
    existing = db.scalar(
        select(ServiceReliabilityProfile).where(
            ServiceReliabilityProfile.organization_id == org,
            ServiceReliabilityProfile.service_id == payload.service_id,
        )
    )
    if existing is not None:
        raise ConflictError("A reliability profile already exists for this service")
    profile = ServiceReliabilityProfile(
        organization_id=org,
        service_id=payload.service_id,
        criticality=payload.criticality,
        recovery_pattern=payload.recovery_pattern,
        rto_minutes=payload.rto_minutes,
        rpo_minutes=payload.rpo_minutes,
        business_function=payload.business_function,
        business_impact_description=payload.business_impact_description,
        is_tier_default=payload.is_tier_default,
        slo_id=payload.slo_id,
        owner=payload.owner,
        notes=payload.notes,
        version=1,
        created_by=user_id,
        updated_by=user_id,
        idempotency_key=key,
        idempotency_fingerprint=fp,
    )
    db.add(profile)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A reliability profile already exists for this service") from None
    _add_version(db, org, profile, user_id, payload.change_summary)
    _audit(
        db,
        org,
        user_id,
        "reliability.profile.created",
        "reliability_profile",
        profile.id,
        {"endpoint_function": "create_profile", "service_id": str(payload.service_id), "version": 1},
    )
    db.commit()
    db.refresh(profile)
    return _profile_detail(db, org, profile), False


def get_profile(db: Session, org: uuid.UUID, profile_id: uuid.UUID) -> dict[str, Any]:
    return _profile_detail(db, org, _get_profile(db, org, profile_id))


def update_profile(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    profile_id: uuid.UUID,
    payload: ProfileUpdate,
) -> dict[str, Any]:
    profile = _get_profile(db, org, profile_id)
    if profile.version != payload.expected_version:
        raise ConflictError(
            "Profile version does not match expected_version",
            details={"current_version": profile.version, "expected_version": payload.expected_version},
        )
    profile.criticality = payload.criticality
    profile.recovery_pattern = payload.recovery_pattern
    profile.rto_minutes = payload.rto_minutes
    profile.rpo_minutes = payload.rpo_minutes
    profile.business_function = payload.business_function
    profile.business_impact_description = payload.business_impact_description
    profile.is_tier_default = payload.is_tier_default
    profile.slo_id = payload.slo_id
    profile.owner = payload.owner
    profile.notes = payload.notes
    profile.version = profile.version + 1
    profile.updated_by = user_id
    profile.updated_at = _now()
    _add_version(db, org, profile, user_id, payload.change_summary)
    _audit(
        db,
        org,
        user_id,
        "reliability.profile.updated",
        "reliability_profile",
        profile.id,
        {
            "endpoint_function": "update_profile",
            "service_id": str(profile.service_id),
            "from_version": payload.expected_version,
            "to_version": profile.version,
        },
    )
    db.commit()
    db.refresh(profile)
    return _profile_detail(db, org, profile)


def delete_profile(
    db: Session, org: uuid.UUID, profile_id: uuid.UUID, user_id: uuid.UUID | None = None
) -> None:
    profile = _get_profile(db, org, profile_id)
    _audit(
        db,
        org,
        user_id,
        "reliability.profile.deleted",
        "reliability_profile",
        profile.id,
        {
            "endpoint_function": "delete_profile",
            "service_id": str(profile.service_id),
            "version": profile.version,
        },
    )
    db.delete(profile)
    db.commit()


def list_profile_versions(
    db: Session, org: uuid.UUID, profile_id: uuid.UUID, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    profile = _get_profile(db, org, profile_id)
    stmt = select(ServiceReliabilityProfileVersion).where(
        ServiceReliabilityProfileVersion.profile_id == profile.id
    )
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ServiceReliabilityProfileVersion.version.desc()).limit(limit).offset(offset)
    ).all()
    items = [
        {
            "id": row.id,
            "profile_id": row.profile_id,
            "service_id": row.service_id,
            "version": row.version,
            "snapshot": row.snapshot or {},
            "changed_by": row.changed_by,
            "change_summary": row.change_summary,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return _page(items, total, limit, offset)


def _analysis_dict(row: ReliabilityAnalysis) -> dict[str, Any]:
    return {
        "id": row.id,
        "analysis_type": row.analysis_type,
        "status": row.status,
        "service_id": row.service_id,
        "target_type": row.target_type,
        "target_ref": row.target_ref,
        "parameters": row.parameters or {},
        "engine_version": row.engine_version,
        "inputs_fingerprint": row.inputs_fingerprint,
        "result": row.result,
        "findings_created": row.findings_created,
        "findings_updated": row.findings_updated,
        "stale_candidate_count": row.stale_candidate_count,
        "error_message": row.error_message,
        "requested_by": row.requested_by,
        "started_at": row.started_at,
        "completed_at": row.completed_at,
        "created_at": row.created_at,
    }


def _resolve_node(graph: Any, target: str | None, service_id: uuid.UUID | None = None) -> str:
    if target:
        if target in graph.nodes:
            return target
        for prefix in ("service:", "resource:", "dependency:"):
            candidate = f"{prefix}{target}"
            if candidate in graph.nodes:
                return candidate
        for node_id, node in graph.nodes.items():
            if getattr(node, "name", None) == target or getattr(node, "id", None) == target:
                return node_id
        raise NotFoundError("Target is not part of the digital twin")
    if service_id is not None:
        for prefix in ("service:", "resource:"):
            candidate = f"{prefix}{service_id}"
            if candidate in graph.nodes:
                return candidate
        raise NotFoundError("Service is not part of the digital twin")
    raise BadRequestError("A target or service_id is required")


def _finding_service_id(db: Session, org: uuid.UUID, data: dict[str, Any]) -> uuid.UUID | None:
    candidates = [data.get("service_id"), (data.get("evidence") or {}).get("service_id")]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            sid = candidate if isinstance(candidate, uuid.UUID) else uuid.UUID(str(candidate))
        except (ValueError, TypeError):
            continue
        exists = db.scalar(select(Service.id).where(Service.organization_id == org, Service.id == sid))
        if exists is not None:
            return sid
    return None


def _persist_finding(
    db: Session,
    org: uuid.UUID,
    analysis: ReliabilityAnalysis,
    data: dict[str, Any],
) -> tuple[int, int]:
    finding_type = _ev(data.get("finding_type") or "evidence_gap")
    target_type = _ev(data.get("target_type") or "service")
    target_ref = str(data.get("target_ref") or "")
    fp = data.get("fingerprint") or dep_engine.fingerprint(finding_type, target_type, target_ref)
    now = _now()
    existing = db.scalar(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.fingerprint == fp,
        )
    )
    if existing is not None:
        existing.last_seen_at = now
        existing.occurrence_count = int(existing.occurrence_count or 0) + 1
        existing.title = str(data.get("title") or existing.title)
        existing.summary = str(data.get("summary") or existing.summary)
        existing.severity = data.get("severity") or existing.severity
        existing.severity_rationale = data.get("severity_rationale") or existing.severity_rationale
        existing.evidence = data.get("evidence") or existing.evidence
        existing.data_gaps = data.get("data_gaps") or existing.data_gaps
        existing.source_id = analysis.id
        existing.updated_at = now
        return 0, 1
    category = _ev(data.get("category") or _MANUAL_CATEGORY.get(finding_type, "evidence"))
    db.add(
        ReliabilityFinding(
            organization_id=org,
            fingerprint=fp,
            finding_type=finding_type,
            category=category,
            severity=data.get("severity") or "medium",
            severity_rationale=data.get("severity_rationale"),
            title=str(data.get("title") or "Reliability finding"),
            summary=str(data.get("summary") or ""),
            target_type=target_type,
            target_ref=target_ref,
            service_id=_finding_service_id(db, org, data),
            source_type="analysis",
            source_id=analysis.id,
            status="open",
            evidence=data.get("evidence") or {},
            data_gaps=list(data.get("data_gaps") or []),
            first_seen_at=now,
            last_seen_at=now,
            occurrence_count=1,
        )
    )
    return 1, 0


def run_analysis(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    payload: AnalysisCreate,
    *,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("run_analysis", idempotency_key, payload.idempotency_key, payload)
    existing = db.scalar(
        select(ReliabilityAnalysis).where(
            ReliabilityAnalysis.organization_id == org,
            ReliabilityAnalysis.idempotency_key == key,
        )
    )
    if existing is not None and _check_replay(
        existing.idempotency_key, existing.idempotency_fingerprint, key, fp, "run_analysis"
    ):
        return _analysis_dict(existing), True
    if payload.service_id is not None:
        _get_service(db, org, payload.service_id)
    started = _now()
    analysis = ReliabilityAnalysis(
        organization_id=org,
        analysis_type=payload.analysis_type,
        status=ReliabilityAnalysisStatus.running,
        service_id=payload.service_id,
        target_type=None,
        target_ref=payload.target_instance or payload.failure_domain or (str(payload.service_id) if payload.service_id else ""),
        parameters={
            "service_id": str(payload.service_id) if payload.service_id else None,
            "target_instance": payload.target_instance,
            "failure_domain": payload.failure_domain,
            "max_depth": payload.max_depth,
            "persist_findings": payload.persist_findings,
        },
        engine_version=ANALYSIS_ENGINE_VERSION,
        inputs_fingerprint=None,
        result=None,
        findings_created=0,
        findings_updated=0,
        stale_candidate_count=0,
        error_message=None,
        requested_by=user_id,
        started_at=started,
        completed_at=None,
        idempotency_key=key,
        idempotency_fingerprint=fp,
    )
    db.add(analysis)
    db.flush()
    try:
        graph = build_twin_graph(db)
        dep_engine.validate_graph(graph)
        analysis.inputs_fingerprint = dep_engine.graph_fingerprint(graph)
        analysis_type = payload.analysis_type
        if analysis_type == ReliabilityAnalysisType.dependency_graph:
            projection = dep_engine.graph_projection(graph)
            result: dict[str, Any] = {"graph": projection, "legend": dict(projection.get("legend") or {})}
            analysis.target_type = "graph"
            analysis.target_ref = "digital_twin"
        elif analysis_type == ReliabilityAnalysisType.spof:
            computed = dep_engine.analyze_dependencies(graph)
            findings = [
                f
                for f in computed.get("findings", [])
                if _ev(f.get("finding_type")) in _ANALYSIS_FINDING_TYPES[analysis_type]
            ]
            result = {
                "findings": findings,
                "summary": computed.get("summary", {}),
                "exposure": computed.get("exposure", {}),
                "data_gaps": computed.get("data_gaps", []),
            }
            analysis.target_type = "graph"
            analysis.target_ref = "digital_twin"
        elif analysis_type == ReliabilityAnalysisType.failure_domain:
            computed = dep_engine.analyze_dependencies(graph)
            findings = [
                f
                for f in computed.get("findings", [])
                if _ev(f.get("finding_type")) in _ANALYSIS_FINDING_TYPES[analysis_type]
            ]
            result = {
                "findings": findings,
                "failure_domains": computed.get("failure_domains", []),
                "data_gaps": computed.get("data_gaps", []),
            }
            analysis.target_type = "failure_domain"
            analysis.target_ref = payload.failure_domain or "all"
        elif analysis_type == ReliabilityAnalysisType.blast_radius:
            node = _resolve_node(graph, payload.target_instance, payload.service_id)
            radius = dep_engine.blast_radius_of(graph, node)
            result = {"target": node, "blast_radius": radius}
            analysis.target_type = "node"
            analysis.target_ref = node
        elif analysis_type == ReliabilityAnalysisType.cascade:
            node = _resolve_node(graph, payload.target_instance, payload.service_id)
            result = {
                "target": node,
                "cascade": dep_engine.cascade_forecast(graph, node, max_depth=payload.max_depth),
            }
            analysis.target_type = "node"
            analysis.target_ref = node
        elif analysis_type == ReliabilityAnalysisType.posture:
            result = build_posture(db, org)
            analysis.target_type = "organization"
            analysis.target_ref = str(org)
        elif analysis_type == ReliabilityAnalysisType.score:
            if payload.service_id is None:
                raise BadRequestError("service_id is required for a score analysis")
            snapshots, _ = compute_scores(
                db,
                org,
                user_id,
                ScoreComputeRequest(service_ids=[payload.service_id], force=True),
                trigger="analysis",
                commit=False,
                required_idempotency=False,
            )
            result = {"scores": snapshots}
            analysis.target_type = "service"
            analysis.target_ref = str(payload.service_id)
        else:
            raise BadRequestError("Unsupported analysis type")
        findings = result.get("findings") or []
        created = updated = 0
        if payload.persist_findings and findings:
            for data in findings:
                c, u = _persist_finding(db, org, analysis, data)
                created += c
                updated += u
        analysis.result = _jsonable(result)
        analysis.findings_created = created
        analysis.findings_updated = updated
        analysis.stale_candidate_count = 0
        analysis.status = ReliabilityAnalysisStatus.completed
        analysis.completed_at = _now()
        _audit(
            db,
            org,
            user_id,
            "reliability.analysis.run",
            "reliability_analysis",
            analysis.id,
            {
                "endpoint_function": "run_analysis",
                "analysis_type": _ev(analysis.analysis_type),
                "service_id": str(payload.service_id) if payload.service_id else None,
                "findings_created": created,
                "findings_updated": updated,
            },
        )
        db.commit()
    except (BadRequestError, NotFoundError) as exc:
        analysis.status = ReliabilityAnalysisStatus.failed
        analysis.error_message = str(exc)
        analysis.completed_at = _now()
        db.commit()
        raise
    except Exception as exc:  # noqa: BLE001
        analysis.status = ReliabilityAnalysisStatus.failed
        analysis.error_message = str(exc)
        analysis.completed_at = _now()
        db.commit()
        raise
    db.refresh(analysis)
    return _analysis_dict(analysis), False


def list_analyses(
    db: Session,
    org: uuid.UUID,
    *,
    analysis_type: str | None = None,
    status: str | None = None,
    service_id: uuid.UUID | None = None,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(ReliabilityAnalysis).where(ReliabilityAnalysis.organization_id == org)
    if analysis_type:
        stmt = stmt.where(ReliabilityAnalysis.analysis_type == analysis_type)
    if status:
        stmt = stmt.where(ReliabilityAnalysis.status == status)
    if service_id:
        stmt = stmt.where(ReliabilityAnalysis.service_id == service_id)
    if from_dt:
        stmt = stmt.where(ReliabilityAnalysis.created_at >= from_dt)
    if to_dt:
        stmt = stmt.where(ReliabilityAnalysis.created_at <= to_dt)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ReliabilityAnalysis.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return _page([_analysis_dict(row) for row in rows], total, limit, offset)


def get_analysis(db: Session, org: uuid.UUID, analysis_id: uuid.UUID) -> dict[str, Any]:
    row = db.scalar(
        select(ReliabilityAnalysis).where(
            ReliabilityAnalysis.organization_id == org,
            ReliabilityAnalysis.id == analysis_id,
        )
    )
    if row is None:
        raise NotFoundError("Reliability analysis not found")
    return _analysis_dict(row)


def dependency_graph(db: Session, org: uuid.UUID) -> dict[str, Any]:
    graph = build_twin_graph(db)
    projection = dep_engine.graph_projection(graph)
    return {
        "graph": projection,
        "inputs_fingerprint": dep_engine.graph_fingerprint(graph),
        "engine_version": ANALYSIS_ENGINE_VERSION,
    }


def dependency_failure_analysis(db: Session, org: uuid.UUID) -> dict[str, Any]:
    graph = build_twin_graph(db)
    result = dep_engine.analyze_dependencies(graph)
    projection = dep_engine.graph_projection(graph)
    return {
        "simulated": False,
        "engine_version": ANALYSIS_ENGINE_VERSION,
        "inputs_fingerprint": dep_engine.graph_fingerprint(graph),
        "nodes": projection.get("nodes", []),
        **result,
    }


def dependency_cascade(db: Session, org: uuid.UUID, *, target: str, max_depth: int = 8) -> dict[str, Any]:
    graph = build_twin_graph(db)
    node = _resolve_node(graph, target)
    return {
        "target": node,
        "max_depth": max_depth,
        "engine_version": ANALYSIS_ENGINE_VERSION,
        "cascade": dep_engine.cascade_forecast(graph, node, max_depth=max_depth),
    }


def dependency_blast_radius(db: Session, org: uuid.UUID, *, target: str | None, service_id: uuid.UUID | None) -> dict[str, Any]:
    graph = build_twin_graph(db)
    node = _resolve_node(graph, target, service_id)
    return {
        "target": node,
        "engine_version": ANALYSIS_ENGINE_VERSION,
        "blast_radius": dep_engine.blast_radius_of(graph, node),
    }


def _finding_detail(db: Session, org: uuid.UUID, finding: ReliabilityFinding) -> dict[str, Any]:
    names = ser.service_names(db, org, [finding.service_id] if finding.service_id else [])
    data = ser.finding_dict(finding, names.get(finding.service_id) if finding.service_id else None)
    data["transitions"] = [
        {"action": "acknowledge", "from": ["open"], "to": "acknowledged"},
        {"action": "resolve", "from": ["open", "acknowledged", "risk_accepted"], "to": "resolved"},
        {"action": "risk-accept", "from": ["open", "acknowledged"], "to": "risk_accepted"},
        {"action": "reopen", "from": ["resolved", "risk_accepted"], "to": "open"},
    ]
    return data


def list_findings(
    db: Session,
    org: uuid.UUID,
    *,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    finding_type: str | None = None,
    service_id: uuid.UUID | None = None,
    target_type: str | None = None,
    source_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(ReliabilityFinding).where(ReliabilityFinding.organization_id == org)
    if status:
        stmt = stmt.where(ReliabilityFinding.status == status)
    if severity:
        stmt = stmt.where(ReliabilityFinding.severity == severity)
    if category:
        stmt = stmt.where(ReliabilityFinding.category == category)
    if finding_type:
        stmt = stmt.where(ReliabilityFinding.finding_type == finding_type)
    if service_id:
        stmt = stmt.where(ReliabilityFinding.service_id == service_id)
    if target_type:
        stmt = stmt.where(ReliabilityFinding.target_type == target_type)
    if source_type:
        stmt = stmt.where(ReliabilityFinding.source_type == source_type)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ReliabilityFinding.last_seen_at.desc(), ReliabilityFinding.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    names = ser.service_names(db, org, [row.service_id for row in rows if row.service_id])
    items = [
        ser.finding_dict(row, names.get(row.service_id) if row.service_id else None)
        for row in rows
    ]
    return _page(items, total, limit, offset)


def create_finding(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    payload: FindingCreate,
    *,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool, bool]:
    key, body_fp = _idempotency("create_finding", idempotency_key, payload.idempotency_key, payload)
    existing = db.scalar(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.idempotency_key == key,
        )
    )
    if existing is not None and _check_replay(
        existing.idempotency_key, existing.idempotency_fingerprint, key, body_fp, "create_finding"
    ):
        return _finding_detail(db, org, existing), True, False
    if payload.service_id is not None:
        _get_service(db, org, payload.service_id)
    finding_type = _ev(payload.finding_type)
    target_type = _ev(payload.target_type)
    natural_fp = dep_engine.fingerprint(finding_type, target_type, payload.target_ref)
    duplicate = db.scalar(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.fingerprint == natural_fp,
        )
    )
    if duplicate is not None:
        return _finding_detail(db, org, duplicate), True, False
    now = _now()
    finding = ReliabilityFinding(
        organization_id=org,
        fingerprint=natural_fp,
        finding_type=finding_type,
        category=_MANUAL_CATEGORY.get(finding_type, "evidence"),
        severity=_ev(payload.severity),
        severity_rationale="Manually recorded finding",
        title=payload.title,
        summary=payload.summary,
        target_type=target_type,
        target_ref=payload.target_ref,
        service_id=payload.service_id,
        source_type="manual",
        source_id=None,
        status="open",
        evidence=dict(payload.evidence or {}),
        data_gaps=list(payload.data_gaps or []),
        first_seen_at=now,
        last_seen_at=now,
        occurrence_count=1,
        idempotency_key=key,
        idempotency_fingerprint=body_fp,
    )
    db.add(finding)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A finding with the same fingerprint already exists") from None
    _audit(
        db,
        org,
        user_id,
        "reliability.finding.created",
        "reliability_finding",
        finding.id,
        {
            "endpoint_function": "create_finding",
            "finding_type": finding_type,
            "severity": _ev(payload.severity),
            "service_id": str(payload.service_id) if payload.service_id else None,
            "created": True,
        },
    )
    db.commit()
    db.refresh(finding)
    return _finding_detail(db, org, finding), False, True


def _transition_guard(
    db: Session,
    endpoint_function: str,
    finding: ReliabilityFinding,
    key: str | None,
    fp: str | None,
) -> bool:
    if _check_replay(
        finding.last_idempotency_key, finding.last_idempotency_fingerprint, key, fp, endpoint_function
    ):
        return True
    return False


def _transition_commit(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    endpoint_function: str,
    finding: ReliabilityFinding,
    key: str | None,
    fp: str | None,
    previous_status: str,
    details: dict[str, Any] | None = None,
) -> None:
    finding.last_idempotency_key = key
    finding.last_idempotency_fingerprint = fp
    payload_details = {
        "endpoint_function": endpoint_function,
        "from_status": previous_status,
        "to_status": _ev(finding.status),
    }
    payload_details.update(details or {})
    _audit(
        db,
        org,
        user_id,
        f"reliability.finding.{endpoint_function}",
        "reliability_finding",
        finding.id,
        payload_details,
    )
    db.commit()
    db.refresh(finding)


def get_finding(db: Session, org: uuid.UUID, finding_id: uuid.UUID) -> dict[str, Any]:
    return _finding_detail(db, org, _get_finding(db, org, finding_id))


def _append_note(finding: ReliabilityFinding, action: str, note: str | None, user_id: uuid.UUID | None) -> None:
    evidence = dict(finding.evidence or {})
    notes = list(evidence.get("transitions") or [])
    notes.append(
        {
            "action": action,
            "note": note,
            "by": str(user_id) if user_id else None,
            "at": _now().isoformat(),
        }
    )
    evidence["transitions"] = notes
    finding.evidence = evidence


def _lock_finding(db: Session, org: uuid.UUID, finding_id: uuid.UUID) -> ReliabilityFinding:
    finding = db.scalar(
        select(ReliabilityFinding)
        .where(ReliabilityFinding.organization_id == org, ReliabilityFinding.id == finding_id)
        .with_for_update()
    )
    if finding is None:
        raise NotFoundError("Reliability finding not found")
    return finding


def acknowledge_finding(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    finding_id: uuid.UUID,
    note: str | None = None,
    *,
    body_key: str | None = None,
    header_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("acknowledge_finding", header_key, body_key, {"note": note})
    finding = _lock_finding(db, org, finding_id)
    if _transition_guard(db, "acknowledge_finding", finding, key, fp):
        return _finding_detail(db, org, finding), True
    if _ev(finding.status) != "open":
        raise ConflictError(
            f"Cannot acknowledge finding in status '{_ev(finding.status)}'",
            details={"current_status": _ev(finding.status), "action": "acknowledge"},
        )
    previous = _ev(finding.status)
    finding.status = "acknowledged"
    finding.acknowledged_by = user_id
    finding.acknowledged_at = _now()
    finding.updated_at = _now()
    _append_note(finding, "acknowledge", note, user_id)
    _transition_commit(db, org, user_id, "acknowledge_finding", finding, key, fp, previous)
    return _finding_detail(db, org, finding), False


def resolve_finding(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    finding_id: uuid.UUID,
    payload: FindingResolveRequest,
    *,
    header_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("resolve_finding", header_key, payload.idempotency_key, payload)
    finding = _lock_finding(db, org, finding_id)
    if _transition_guard(db, "resolve_finding", finding, key, fp):
        return _finding_detail(db, org, finding), True
    if _ev(finding.status) not in ("open", "acknowledged", "risk_accepted"):
        raise ConflictError(
            f"Cannot resolve finding in status '{_ev(finding.status)}'",
            details={"current_status": _ev(finding.status), "action": "resolve"},
        )
    previous = _ev(finding.status)
    finding.status = "resolved"
    finding.resolved_by = user_id
    finding.resolved_at = _now()
    finding.resolution_note = payload.resolution_note
    finding.updated_at = _now()
    _append_note(finding, "resolve", payload.resolution_note, user_id)
    _transition_commit(db, org, user_id, "resolve_finding", finding, key, fp, previous)
    return _finding_detail(db, org, finding), False


def risk_accept_finding(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    finding_id: uuid.UUID,
    payload: FindingRiskAcceptRequest,
    *,
    header_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("risk_accept_finding", header_key, payload.idempotency_key, payload)
    finding = _lock_finding(db, org, finding_id)
    if _transition_guard(db, "risk_accept_finding", finding, key, fp):
        return _finding_detail(db, org, finding), True
    until = payload.until if payload.until.tzinfo else payload.until.replace(tzinfo=timezone.utc)
    if _ev(finding.status) not in ("open", "acknowledged"):
        raise ConflictError(
            f"Cannot risk-accept finding in status '{_ev(finding.status)}'",
            details={"current_status": _ev(finding.status), "action": "risk_accept"},
        )
    if until <= _now():
        raise UnprocessableError("risk acceptance 'until' must be in the future")
    previous = _ev(finding.status)
    finding.status = "risk_accepted"
    finding.risk_accepted_by = user_id
    finding.risk_accepted_at = _now()
    finding.risk_accepted_until = until
    finding.risk_acceptance_reason = payload.reason
    finding.updated_at = _now()
    _append_note(finding, "risk_accept", payload.reason, user_id)
    _transition_commit(db, org, user_id, "risk_accept_finding", finding, key, fp, previous)
    return _finding_detail(db, org, finding), False


def reopen_finding(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    finding_id: uuid.UUID,
    note: str | None = None,
    *,
    body_key: str | None = None,
    header_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    key, fp = _idempotency("reopen_finding", header_key, body_key, {"note": note})
    finding = _lock_finding(db, org, finding_id)
    if _transition_guard(db, "reopen_finding", finding, key, fp):
        return _finding_detail(db, org, finding), True
    if _ev(finding.status) not in ("resolved", "risk_accepted"):
        raise ConflictError(
            f"Cannot reopen finding in status '{_ev(finding.status)}'",
            details={"current_status": _ev(finding.status), "action": "reopen"},
        )
    previous = _ev(finding.status)
    finding.status = "open"
    finding.resolved_by = None
    finding.resolved_at = None
    finding.resolution_note = ""
    finding.risk_accepted_by = None
    finding.risk_accepted_at = None
    finding.risk_accepted_until = None
    finding.risk_acceptance_reason = ""
    finding.updated_at = _now()
    _append_note(finding, "reopen", note, user_id)
    _transition_commit(db, org, user_id, "reopen_finding", finding, key, fp, previous)
    return _finding_detail(db, org, finding), False


def link_finding_incident(
    db: Session,
    org: uuid.UUID,
    actor: Any,
    finding_id: uuid.UUID,
    payload: FindingLinkIncidentRequest,
    *,
    header_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    from app.services.command_service import CommandService

    key, fp = _idempotency("link_finding_incident", header_key, payload.idempotency_key, payload)
    finding = _lock_finding(db, org, finding_id)
    if _transition_guard(db, "link_finding_incident", finding, key, fp):
        return _finding_detail(db, org, finding), True
    service = CommandService(db)
    timeline_payload = {
        "event_type": "note",
        "title": f"Reliability finding linked: {finding.title}"[:240],
        "body": f"Finding {finding.id} ({_ev(finding.severity)}, {_ev(finding.status)}) linked to this incident.",
        "visibility": "responders",
        "references": (
            [{"type": "service", "id": str(finding.service_id)}]
            if finding.service_id is not None
            else []
        ),
        "metadata": {"reliability_finding_id": str(finding.id)},
    }
    timeline_key = f"finding-link:{finding.id}:{key}"
    try:
        event, _ = service.create_timeline_entry(
            org,
            payload.incident_id,
            actor,
            timeline_payload,
            idempotency_key=timeline_key,
        )
    except LookupError:
        raise NotFoundError("Incident not found") from None
    evidence = dict(finding.evidence or {})
    incident_id = str(payload.incident_id)
    evidence["incident_id"] = incident_id
    links = list(evidence.get("incident_links") or [])
    links.append({"incident_id": incident_id, "timeline_event_id": str(event.id)})
    evidence["incident_links"] = links
    finding.evidence = evidence
    finding.last_seen_at = _now()
    finding.updated_at = _now()
    finding.last_idempotency_key = key
    finding.last_idempotency_fingerprint = fp
    _audit(
        db,
        org,
        getattr(actor, "id", None),
        "reliability.finding.linked_incident",
        "reliability_finding",
        finding.id,
        {
            "endpoint_function": "link_finding_incident",
            "incident_id": incident_id,
            "timeline_event_id": str(event.id),
        },
    )
    db.commit()
    db.refresh(finding)
    data = _finding_detail(db, org, finding)
    data["linked_incident_id"] = payload.incident_id
    data["timeline_event_id"] = event.id
    return data, False


def _control_dict(row: ServiceResilienceControl) -> dict[str, Any]:
    return {
        "id": row.id,
        "service_id": row.service_id,
        "control_type": row.control_type,
        "target_ref": row.target_ref,
        "expectation": row.expectation or {},
        "observed_value": row.observed_value,
        "observation_source": row.observation_source,
        "assessment_status": row.assessment_status,
        "recommendation": row.recommendation,
        "recommended_config": row.recommended_config,
        "recommendation_applied": row.recommendation_applied,
        "applied_by": row.applied_by,
        "applied_at": row.applied_at,
        "applied_evidence": row.applied_evidence,
        "evidence": row.evidence or {},
        "assessed_by": row.assessed_by,
        "assessed_at": row.assessed_at,
        "version": row.version,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _engine_control_row(row: ServiceResilienceControl) -> dict[str, Any]:
    ctype = _ENGINE_CONTROL_TYPE.get(_ev(row.control_type), _ev(row.control_type))
    return {
        "service_id": row.service_id,
        "control_type": ctype,
        "target_ref": row.target_ref,
        "expectation": row.expectation or {},
        "observed_value": row.observed_value,
        "observation_source": _ev(row.observation_source),
        "evidence": row.evidence or {},
        "recommendation_applied": bool(row.recommendation_applied),
        "applied_evidence": row.applied_evidence,
    }


def _control_items(
    db: Session,
    org: uuid.UUID,
    *,
    service_id: uuid.UUID | None = None,
    control_type: str | None = None,
    assessment_status: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(ServiceResilienceControl).where(ServiceResilienceControl.organization_id == org)
    if service_id:
        stmt = stmt.where(ServiceResilienceControl.service_id == service_id)
    if control_type:
        stmt = stmt.where(ServiceResilienceControl.control_type == control_type)
    if assessment_status:
        stmt = stmt.where(ServiceResilienceControl.assessment_status == assessment_status)
    rows = db.scalars(
        stmt.order_by(ServiceResilienceControl.service_id, ServiceResilienceControl.control_type, ServiceResilienceControl.target_ref)
    ).all()
    return [_control_dict(row) for row in rows]


def list_service_controls(
    db: Session,
    org: uuid.UUID,
    *,
    service_id: uuid.UUID | None = None,
    control_type: str | None = None,
    assessment_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(ServiceResilienceControl).where(ServiceResilienceControl.organization_id == org)
    if service_id:
        stmt = stmt.where(ServiceResilienceControl.service_id == service_id)
    if control_type:
        stmt = stmt.where(ServiceResilienceControl.control_type == control_type)
    if assessment_status:
        stmt = stmt.where(ServiceResilienceControl.assessment_status == assessment_status)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ServiceResilienceControl.service_id, ServiceResilienceControl.control_type, ServiceResilienceControl.target_ref)
        .limit(limit)
        .offset(offset)
    ).all()
    return _page([_control_dict(row) for row in rows], total, limit, offset)


def upsert_service_control(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    service_id: uuid.UUID,
    payload: ControlUpsert,
    *,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool, bool]:
    key, fp = _idempotency(
        "upsert_service_control", idempotency_key, getattr(payload, "idempotency_key", None), payload
    )
    _get_service(db, org, service_id)
    if payload.recommendation_applied and not payload.applied_evidence:
        raise UnprocessableError("applied_evidence is required when recommendation_applied is true")
    control_type = _ev(payload.control_type)
    engine_type = _ENGINE_CONTROL_TYPE.get(control_type, control_type)
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"control:{org}:{service_id}:{control_type}:{payload.target_ref}"},
    )
    by_key = db.scalar(
        select(ServiceResilienceControl).where(
            ServiceResilienceControl.organization_id == org,
            ServiceResilienceControl.last_idempotency_key == key,
        )
    )
    if by_key is not None and _check_replay(
        by_key.last_idempotency_key,
        by_key.last_idempotency_fingerprint,
        key,
        fp,
        "upsert_service_control",
    ):
        return _control_dict(by_key), True, False
    existing = db.scalar(
        select(ServiceResilienceControl)
        .where(
            ServiceResilienceControl.organization_id == org,
            ServiceResilienceControl.service_id == service_id,
            ServiceResilienceControl.control_type == payload.control_type,
            ServiceResilienceControl.target_ref == payload.target_ref,
        )
        .with_for_update()
    )
    created = existing is None
    if existing is not None:
        if payload.expected_version is None or payload.expected_version != existing.version:
            raise ConflictError(
                "Control version does not match expected_version",
                details={
                    "current_version": existing.version,
                    "expected_version": payload.expected_version,
                },
            )
        row = existing
        row.version = row.version + 1
    else:
        if payload.expected_version is not None:
            raise ConflictError(
                "Control does not exist for the supplied expected_version",
                details={"expected_version": payload.expected_version},
            )
        row = ServiceResilienceControl(
            organization_id=org,
            service_id=service_id,
            control_type=payload.control_type,
            target_ref=payload.target_ref,
            version=1,
        )
        db.add(row)
    expectation = dict(payload.expectation or {}) or control_engine.expectation_template(engine_type)
    now = _now()
    row.expectation = expectation
    row.observed_value = payload.observed_value
    row.observation_source = payload.observation_source
    row.evidence = dict(payload.evidence or {})
    row.recommendation_applied = bool(payload.recommendation_applied)
    if row.recommendation_applied:
        row.applied_by = user_id
        row.applied_at = now
        row.applied_evidence = dict(payload.applied_evidence or {})
    row.assessed_by = user_id
    row.assessed_at = now
    engine_row = {
        "service_id": service_id,
        "control_type": engine_type,
        "target_ref": payload.target_ref,
        "expectation": expectation,
        "observed_value": payload.observed_value,
        "observation_source": _ev(payload.observation_source),
        "evidence": row.evidence,
        "recommendation_applied": row.recommendation_applied,
        "applied_evidence": row.applied_evidence,
    }
    try:
        assessment = control_engine.assess(engine_row)
    except control_engine.ControlValidationError as exc:
        db.rollback()
        raise BadRequestError(str(exc)) from None
    row.assessment_status = assessment["status"]
    recommendation = control_engine.recommend(engine_row)
    if isinstance(recommendation, dict):
        row.recommendation = str(recommendation.get("text") or "")
        row.recommended_config = dict(recommendation.get("recommended_config") or {})
    else:
        row.recommendation = ""
        row.recommended_config = {}
    row.updated_at = now
    row.last_idempotency_key = key
    row.last_idempotency_fingerprint = fp
    db.flush()
    _audit(
        db,
        org,
        user_id,
        "reliability.control.upserted",
        "service_resilience_control",
        row.id,
        {
            "endpoint_function": "upsert_service_control",
            "service_id": str(service_id),
            "control_type": control_type,
            "target_ref": payload.target_ref,
            "assessment_status": row.assessment_status,
            "version": row.version,
            "created": created,
        },
    )
    db.commit()
    db.refresh(row)
    return _control_dict(row), False, created


def _score_inputs(db: Session, org: uuid.UUID, service: Service, profile: ServiceReliabilityProfile | None) -> dict[str, Any]:
    slo = None
    slo_row = db.scalar(
        select(SLO)
        .where(SLO.organization_id == org, SLO.service_id == service.id, SLO.is_active.is_(True))
        .order_by(SLO.created_at.desc())
        .limit(1)
    )
    if slo_row is not None and slo_row.last_budget_remaining_percent is not None:
        slo = {"has_slo": True, "budget_remaining_percent": float(slo_row.last_budget_remaining_percent)}

    finding_rows = db.scalars(
        select(ReliabilityFinding).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.service_id == service.id,
            ReliabilityFinding.status.in_(("open", "acknowledged", "risk_accepted")),
        )
    ).all()
    findings = [
        {
            "category": _ev(row.category),
            "type": _ev(row.finding_type),
            "severity": _ev(row.severity),
            "status": _ev(row.status),
        }
        for row in finding_rows
    ]

    now = _now()
    policies = db.scalars(
        select(BackupPolicy).where(BackupPolicy.organization_id == org, BackupPolicy.service_id == service.id)
    ).all()
    policy_ids = [p.id for p in policies]
    runs: list[BackupRun] = []
    if policy_ids:
        window_start = now - timedelta(days=30)
        runs = db.scalars(
            select(BackupRun).where(
                BackupRun.organization_id == org,
                BackupRun.policy_id.in_(policy_ids),
                BackupRun.created_at >= window_start,
            )
        ).all()
    succeeded_runs = [r for r in runs if _ev(r.status) == "succeeded"]
    covered = {r.policy_id for r in succeeded_runs}
    latest_success = max(succeeded_runs, key=lambda r: r.completed_at or r.created_at, default=None)
    latest_verified = False
    if latest_success is not None:
        verification = db.scalar(
            select(BackupVerification).where(
                BackupVerification.organization_id == org,
                BackupVerification.backup_run_id == latest_success.id,
            )
        )
        latest_verified = _verification_passed(latest_success, verification)
    backup = {
        "targets_total": len(policies),
        "targets_covered": len(covered),
        "runs_in_window": len(runs),
        "runs_succeeded": len(succeeded_runs),
        "latest_success_verified": latest_verified,
    }

    approved_plan = db.scalar(
        select(RecoveryPlan.id).where(
            RecoveryPlan.organization_id == org,
            RecoveryPlan.service_id == service.id,
            RecoveryPlan.status == "approved",
        ).limit(1)
    )
    drill_met = db.scalar(
        select(RecoveryDrill.id).where(
            RecoveryDrill.organization_id == org,
            RecoveryDrill.service_id == service.id,
            RecoveryDrill.objective_met.is_(True),
        ).limit(1)
    )
    restore_passed = db.scalar(
        select(RestoreValidation.id).where(
            RestoreValidation.organization_id == org,
            RestoreValidation.service_id == service.id,
            RestoreValidation.status == "passed",
        ).limit(1)
    )
    recovery = {
        "has_approved_plan": approved_plan is not None,
        "drill_met_objective": drill_met is not None,
        "restore_validation_passed": restore_passed is not None,
    }
    observability = {
        "monitoring_enabled": bool(service.monitoring_enabled),
        "telemetry_healthy": bool(service.last_checked_at) and _ev(service.status) in ("healthy", "up", "operational"),
        "profile_present": profile is not None,
    }
    return {
        "slo": slo,
        "findings": findings,
        "backup": backup,
        "recovery": recovery,
        "dependencies": None,
        "observability": observability,
    }


def _verification_passed(run: BackupRun, verification: Any) -> bool:
    state = (getattr(run, "verification_state", None) or "")
    if str(_ev(state)).lower() in ("passed", "verified", "succeeded", "success"):
        return True
    if verification is not None:
        status = str(_ev(getattr(verification, "status", "") or "")).lower()
        return status in ("passed", "verified", "succeeded", "success")
    return False


def _latest_snapshot(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> ResilienceScoreSnapshot | None:
    return db.scalar(
        select(ResilienceScoreSnapshot)
        .where(
            ResilienceScoreSnapshot.organization_id == org,
            ResilienceScoreSnapshot.service_id == service_id,
        )
        .order_by(ResilienceScoreSnapshot.computed_at.desc())
        .limit(1)
    )


def _serialize_snapshots(db: Session, org: uuid.UUID, rows: list[ResilienceScoreSnapshot]) -> list[dict[str, Any]]:
    names = ser.service_names(db, org, [r.service_id for r in rows])
    return [ser.score_snapshot_dict(row, names.get(row.service_id)) for row in rows]


def compute_scores(
    db: Session,
    org: uuid.UUID,
    user_id: uuid.UUID | None,
    payload: ScoreComputeRequest,
    *,
    trigger: str = "manual",
    commit: bool = True,
    header_key: str | None = None,
    required_idempotency: bool = True,
) -> tuple[list[dict[str, Any]], bool]:
    key, fp = _idempotency(
        "compute_scores",
        header_key,
        getattr(payload, "idempotency_key", None),
        payload,
        required=required_idempotency,
    )
    if key is not None:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
            {"k": f"compute_scores:{org}:{key}"},
        )
        replay_rows = db.scalars(
            select(ResilienceScoreSnapshot)
            .where(
                ResilienceScoreSnapshot.organization_id == org,
                ResilienceScoreSnapshot.idempotency_key == key,
            )
            .order_by(ResilienceScoreSnapshot.computed_at)
        ).all()
        if replay_rows:
            first = replay_rows[0]
            _check_replay(
                first.idempotency_key, first.idempotency_fingerprint, key, fp, "compute_scores"
            )
            return _serialize_snapshots(db, org, list(replay_rows)), True
    if payload.service_ids is not None:
        services = [_get_service(db, org, sid) for sid in payload.service_ids]
    else:
        profile_services = select(ServiceReliabilityProfile.service_id).where(
            ServiceReliabilityProfile.organization_id == org
        )
        services = db.scalars(
            select(Service).where(
                Service.organization_id == org,
                Service.id.in_(profile_services),
            )
        ).all()
    now = _now()
    rows: list[ResilienceScoreSnapshot] = []
    created_count = 0
    for service in services:
        profile = db.scalar(
            select(ServiceReliabilityProfile).where(
                ServiceReliabilityProfile.organization_id == org,
                ServiceReliabilityProfile.service_id == service.id,
            )
        )
        inputs = _score_inputs(db, org, service, profile)
        scored = scoring.score_service(**inputs)
        latest = _latest_snapshot(db, org, service.id)
        if (
            not payload.force
            and latest is not None
            and latest.inputs_fingerprint == scored["inputs_fingerprint"]
            and latest.computed_at is not None
            and (now - (latest.computed_at if latest.computed_at.tzinfo else latest.computed_at.replace(tzinfo=timezone.utc)))
            < timedelta(hours=1)
        ):
            rows.append(latest)
            continue
        row = ResilienceScoreSnapshot(
            organization_id=org,
            service_id=service.id,
            method_version=scored["method_version"],
            overall_score=scored["overall_score"],
            grade=scored["grade"],
            confidence=scored["confidence"],
            subscores=scored["subscores"],
            weights=scored["weights"],
            inputs=scored["inputs"],
            data_gaps=scored["data_gaps"],
            inputs_fingerprint=scored["inputs_fingerprint"],
            trigger=trigger,
            computed_at=now,
            idempotency_key=key,
            idempotency_fingerprint=fp,
        )
        db.add(row)
        rows.append(row)
        created_count += 1
    if commit:
        for row in rows:
            if getattr(row, "id", None) is None:
                db.flush()
        _audit(
            db,
            org,
            user_id,
            "reliability.scores.computed",
            "resilience_score_snapshot",
            rows[0].id if rows else "",
            {
                "endpoint_function": "compute_scores",
                "service_ids": [str(row.service_id) for row in rows],
                "trigger": trigger,
                "created": created_count,
            },
        )
        db.commit()
    else:
        db.flush()
    for row in rows:
        if getattr(row, "id", None) is None:
            db.flush()
    return _serialize_snapshots(db, org, rows), False


def list_scores(
    db: Session,
    org: uuid.UUID,
    *,
    service_id: uuid.UUID | None = None,
    grade: str | None = None,
    confidence: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(ResilienceScoreSnapshot).where(ResilienceScoreSnapshot.organization_id == org)
    if service_id:
        stmt = stmt.where(ResilienceScoreSnapshot.service_id == service_id)
    if grade:
        stmt = stmt.where(ResilienceScoreSnapshot.grade == grade)
    if confidence:
        stmt = stmt.where(ResilienceScoreSnapshot.confidence == confidence)
    if min_score is not None:
        stmt = stmt.where(ResilienceScoreSnapshot.overall_score >= min_score)
    if max_score is not None:
        stmt = stmt.where(ResilienceScoreSnapshot.overall_score <= max_score)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ResilienceScoreSnapshot.computed_at.desc()).limit(limit).offset(offset)
    ).all()
    return _page(_serialize_snapshots(db, org, list(rows)), total, limit, offset)


def latest_score(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> dict[str, Any]:
    _get_service(db, org, service_id)
    row = _latest_snapshot(db, org, service_id)
    if row is None:
        raise NotFoundError("No resilience score snapshot found for service")
    return _serialize_snapshots(db, org, [row])[0]


def score_history(
    db: Session,
    org: uuid.UUID,
    service_id: uuid.UUID,
    *,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    _get_service(db, org, service_id)
    stmt = select(ResilienceScoreSnapshot).where(
        ResilienceScoreSnapshot.organization_id == org,
        ResilienceScoreSnapshot.service_id == service_id,
    )
    if from_dt is not None:
        stmt = stmt.where(ResilienceScoreSnapshot.computed_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(ResilienceScoreSnapshot.computed_at <= to_dt)
    total = _count(db, stmt)
    rows = db.scalars(
        stmt.order_by(ResilienceScoreSnapshot.computed_at.desc()).limit(limit).offset(offset)
    ).all()
    return _page(_serialize_snapshots(db, org, list(rows)), total, limit, offset)


def _measurement_records(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    def row_dict(row: Any, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": str(row.id),
            "status": _ev(row.status),
            "started_at": row.started_at,
            "completed_at": row.completed_at,
            "created_at": row.created_at,
            "rto_target_minutes": getattr(row, "rto_target_minutes", None),
            "rpo_target_minutes": getattr(row, "rpo_target_minutes", None),
            "rto_achieved_minutes": getattr(row, "rto_achieved_minutes", None),
            "rpo_achieved_minutes": getattr(row, "rpo_achieved_minutes", None),
            "objective_met": getattr(row, "objective_met", None),
        }
        if extra:
            data.update(extra)
        return data

    drills = db.scalars(
        select(RecoveryDrill).where(
            RecoveryDrill.organization_id == org,
            RecoveryDrill.service_id == service_id,
        )
    ).all()
    validations = db.scalars(
        select(RestoreValidation).where(
            RestoreValidation.organization_id == org,
            RestoreValidation.service_id == service_id,
        )
    ).all()
    executions = db.scalars(
        select(RecoveryExecution).where(
            RecoveryExecution.organization_id == org,
            RecoveryExecution.service_id == service_id,
        )
    ).all() if hasattr(RecoveryExecution, "service_id") else []
    return {
        "drills": [row_dict(row, {"title": row.title}) for row in drills],
        "restore_validations": [row_dict(row, {"isolated_target": row.isolated_target}) for row in validations],
        "executions": [row_dict(row, {"mode": _ev(row.mode)}) for row in executions],
    }


def _measurement_source(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if not record:
        return None
    return {
        "source": record.get("source"),
        "id": record.get("id"),
        "measured_at": record.get("measured_at").isoformat() if record.get("measured_at") else None,
        "status": record.get("record", {}).get("status"),
    }


def _objective_for_service(
    db: Session,
    org: uuid.UUID,
    service: Service,
    profile: ServiceReliabilityProfile | None,
) -> dict[str, Any]:
    rto_target = profile.rto_minutes if profile else None
    rpo_target = profile.rpo_minutes if profile else None
    records = _measurement_records(db, org, service.id)
    latest = rto_rpo.latest_measurement(
        profile=None,
        drills=records["drills"],
        restore_validations=records["restore_validations"],
        executions=records["executions"],
    )
    record = latest["record"] if latest else None
    achieved_rto = record.get("rto_achieved_minutes") if record else None
    achieved_rpo = record.get("rpo_achieved_minutes") if record else None
    if rto_target is None and record is not None:
        rto_target = record.get("rto_target_minutes")
    if rpo_target is None and record is not None:
        rpo_target = record.get("rpo_target_minutes")
    rto_eval = rto_rpo.evaluate_rto(achieved_rto, rto_target)
    rpo_eval = rto_rpo.evaluate_rpo(achieved_rpo, rpo_target)
    combined = rto_rpo.combine_objectives(rto_eval, rpo_eval)
    data_gaps = list(combined.get("data_gaps") or [])
    if profile is None:
        data_gaps.append("reliability_profile_missing")
    measured_at = latest["measured_at"] if latest else None
    return {
        "service_id": service.id,
        "service_name": service.name,
        "criticality": _ev(profile.criticality) if profile else _ev(getattr(service, "tier", None)),
        "business_function": profile.business_function if profile else None,
        "business_impact_description": profile.business_impact_description if profile else None,
        "rto_target_minutes": rto_target,
        "rpo_target_minutes": rpo_target,
        "is_tier_default": bool(profile.is_tier_default) if profile else True,
        "achieved_rto_minutes": achieved_rto,
        "achieved_rpo_minutes": achieved_rpo,
        "measurement_source": _measurement_source(latest),
        "compliance": combined.get("status", "unknown"),
        "measurement_stale": rto_rpo.stale(measured_at, _now(), OBJECTIVE_STALE_HOURS * 60),
        "data_gaps": sorted(set(data_gaps)),
        "profile_updated_at": profile.updated_at if profile else None,
    }


def _objective_items(
    db: Session,
    org: uuid.UUID,
    *,
    criticality: str | None = None,
    compliance: str | None = None,
    service_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    stmt = select(ServiceReliabilityProfile).where(ServiceReliabilityProfile.organization_id == org)
    if service_id:
        stmt = stmt.where(ServiceReliabilityProfile.service_id == service_id)
    if criticality:
        stmt = stmt.where(ServiceReliabilityProfile.criticality == criticality)
    profiles = db.scalars(stmt.order_by(ServiceReliabilityProfile.criticality)).all()
    items: list[dict[str, Any]] = []
    for profile in profiles:
        service = _get_service(db, org, profile.service_id)
        item = _objective_for_service(db, org, service, profile)
        if compliance and item["compliance"] != compliance:
            continue
        items.append(item)
    return items


def list_objectives(
    db: Session,
    org: uuid.UUID,
    *,
    criticality: str | None = None,
    compliance: str | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    items = _objective_items(
        db, org, criticality=criticality, compliance=compliance, service_id=service_id
    )
    return _page(items[offset : offset + limit], len(items), limit, offset)


def objective_trend(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> dict[str, Any]:
    service = _get_service(db, org, service_id)
    profile = db.scalar(
        select(ServiceReliabilityProfile).where(
            ServiceReliabilityProfile.organization_id == org,
            ServiceReliabilityProfile.service_id == service_id,
        )
    )
    rto_target = profile.rto_minutes if profile else None
    rpo_target = profile.rpo_minutes if profile else None
    objective = _objective_for_service(db, org, service, profile)
    records = _measurement_records(db, org, service_id)
    points: list[dict[str, Any]] = []
    for source_type, key in (
        ("drill", "drills"),
        ("restore_validation", "restore_validations"),
        ("recovery_execution", "executions"),
    ):
        for rec in records[key]:
            occurred = rec.get("completed_at") or rec.get("started_at") or rec.get("created_at")
            achieved_rto = rec.get("rto_achieved_minutes")
            achieved_rpo = rec.get("rpo_achieved_minutes")
            rto_target_v = rto_target if rto_target is not None else rec.get("rto_target_minutes")
            rpo_target_v = rpo_target if rpo_target is not None else rec.get("rpo_target_minutes")
            rto_eval = rto_rpo.evaluate_rto(achieved_rto, rto_target_v)
            rpo_eval = rto_rpo.evaluate_rpo(achieved_rpo, rpo_target_v)
            combined = rto_rpo.combine_objectives(rto_eval, rpo_eval)
            points.append(
                {
                    "occurred_at": occurred,
                    "source_type": source_type,
                    "source_id": rec["id"],
                    "rto_achieved_minutes": achieved_rto,
                    "rpo_achieved_minutes": achieved_rpo,
                    "rto_target_minutes": rto_target_v,
                    "rpo_target_minutes": rpo_target_v,
                    "objective_met": combined.get("objective_met"),
                    "status": combined.get("status", "unknown"),
                }
            )
    points.sort(key=lambda p: (p["occurred_at"] is None, p["occurred_at"] or _now()))
    return {
        "service_id": service_id,
        "rto_target_minutes": rto_target,
        "rpo_target_minutes": rpo_target,
        "compliance": objective["compliance"],
        "points": points,
    }


def _evidence_item(
    *,
    entity_type: str,
    entity_id: Any,
    label: str,
    summary: str,
    occurred_at: datetime | None,
    service_id: uuid.UUID | None = None,
    incident_id: uuid.UUID | None = None,
    actor: str | None = None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "entity_type": entity_type,
        "entity_id": str(entity_id),
        "label": label,
        "summary": summary,
        "service_id": service_id,
        "incident_id": incident_id,
        "actor": actor,
        "occurred_at": occurred_at or _now(),
        "provenance": provenance or {},
    }


def list_evidence(
    db: Session,
    org: uuid.UUID,
    *,
    entity_type: str | None = None,
    service_id: uuid.UUID | None = None,
    incident_id: uuid.UUID | None = None,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []

    if entity_type in (None, "finding"):
        stmt = select(ReliabilityFinding).where(ReliabilityFinding.organization_id == org)
        if service_id:
            stmt = stmt.where(ReliabilityFinding.service_id == service_id)
        for row in db.scalars(stmt).all():
            linked_incident = None
            if (row.evidence or {}).get("incident_id"):
                try:
                    linked_incident = uuid.UUID(str(row.evidence["incident_id"]))
                except ValueError:
                    linked_incident = None
            items.append(
                _evidence_item(
                    entity_type="finding",
                    entity_id=row.id,
                    label=row.title,
                    summary=f"{_ev(row.finding_type)} ({_ev(row.severity)}, {_ev(row.status)})",
                    occurred_at=row.last_seen_at or row.created_at,
                    service_id=row.service_id,
                    incident_id=linked_incident,
                    actor=str(_ev(row.source_type)),
                    provenance={
                        "source_type": _ev(row.source_type),
                        "source_id": str(row.source_id) if row.source_id else None,
                        "status": _ev(row.status),
                        "fingerprint": row.fingerprint,
                    },
                )
            )
    if entity_type in (None, "analysis"):
        stmt = select(ReliabilityAnalysis).where(ReliabilityAnalysis.organization_id == org)
        if service_id:
            stmt = stmt.where(ReliabilityAnalysis.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="analysis",
                    entity_id=row.id,
                    label=f"{_ev(row.analysis_type)} analysis",
                    summary=f"{_ev(row.status)} on {row.target_ref or 'digital twin'}",
                    occurred_at=row.completed_at or row.started_at or row.created_at,
                    service_id=row.service_id,
                    actor=str(row.requested_by) if row.requested_by else None,
                    provenance={
                        "analysis_type": _ev(row.analysis_type),
                        "engine_version": row.engine_version,
                        "inputs_fingerprint": row.inputs_fingerprint,
                    },
                )
            )
    if entity_type in (None, "score"):
        stmt = select(ResilienceScoreSnapshot).where(ResilienceScoreSnapshot.organization_id == org)
        if service_id:
            stmt = stmt.where(ResilienceScoreSnapshot.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="score",
                    entity_id=row.id,
                    label=f"Resilience score {row.overall_score} ({_ev(row.grade)})",
                    summary=f"confidence {_ev(row.confidence)}, method {row.method_version}",
                    occurred_at=row.computed_at,
                    service_id=row.service_id,
                    provenance={"inputs_fingerprint": row.inputs_fingerprint, "trigger": row.trigger},
                )
            )
    if entity_type in (None, "control"):
        stmt = select(ServiceResilienceControl).where(ServiceResilienceControl.organization_id == org)
        if service_id:
            stmt = stmt.where(ServiceResilienceControl.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="control",
                    entity_id=row.id,
                    label=f"{_ev(row.control_type)} control",
                    summary=f"{_ev(row.assessment_status)} ({_ev(row.observation_source)})",
                    occurred_at=row.assessed_at or row.updated_at or row.created_at,
                    service_id=row.service_id,
                    actor=str(row.assessed_by) if row.assessed_by else None,
                    provenance={"version": row.version, "recommendation_applied": row.recommendation_applied},
                )
            )
    if entity_type in (None, "drill"):
        stmt = select(RecoveryDrill).where(RecoveryDrill.organization_id == org)
        if service_id:
            stmt = stmt.where(RecoveryDrill.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="drill",
                    entity_id=row.id,
                    label=row.title,
                    summary=f"drill {_ev(row.status)}",
                    occurred_at=row.completed_at or row.started_at or row.created_at,
                    service_id=row.service_id,
                    actor=str(row.performed_by) if row.performed_by else None,
                    provenance={
                        "rto_achieved_minutes": row.rto_achieved_minutes,
                        "rpo_achieved_minutes": row.rpo_achieved_minutes,
                        "objective_met": row.objective_met,
                    },
                )
            )
    if entity_type in (None, "restore_validation"):
        stmt = select(RestoreValidation).where(RestoreValidation.organization_id == org)
        if service_id:
            stmt = stmt.where(RestoreValidation.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="restore_validation",
                    entity_id=row.id,
                    label=f"Restore validation on {row.isolated_target}",
                    summary=f"validation {_ev(row.status)}",
                    occurred_at=row.completed_at or row.started_at or row.created_at,
                    service_id=row.service_id,
                    actor=str(row.performed_by) if row.performed_by else None,
                    provenance={
                        "rto_achieved_minutes": row.rto_achieved_minutes,
                        "rpo_achieved_minutes": row.rpo_achieved_minutes,
                        "objective_met": row.objective_met,
                    },
                )
            )
    if entity_type in (None, "backup_run"):
        stmt = select(BackupRun).where(BackupRun.organization_id == org)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="backup_run",
                    entity_id=row.id,
                    label=f"Backup run ({_ev(row.backup_type)})",
                    summary=f"backup run {_ev(row.status)}",
                    occurred_at=row.completed_at or row.started_at or row.created_at,
                    service_id=None,
                    actor=str(row.created_by) if row.created_by else None,
                    provenance={
                        "policy_id": str(row.policy_id),
                        "verification_state": row.verification_state,
                    },
                )
            )
    if entity_type in (None, "experiment"):
        stmt = select(ResilienceExperiment).where(ResilienceExperiment.organization_id == org)
        if service_id:
            stmt = stmt.where(ResilienceExperiment.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="experiment",
                    entity_id=row.id,
                    label=row.name,
                    summary=f"{_ev(row.experiment_type)} experiment {_ev(row.status)}",
                    occurred_at=getattr(row, "completed_at", None) or getattr(row, "started_at", None) or row.created_at,
                    service_id=row.service_id,
                    actor=str(row.created_by) if getattr(row, "created_by", None) else None,
                    provenance={"experiment_type": _ev(row.experiment_type), "fault_kind": _ev(row.fault_kind)},
                )
            )
    if entity_type in (None, "insight"):
        stmt = select(ReliabilityInsight).where(ReliabilityInsight.organization_id == org)
        if service_id:
            stmt = stmt.where(ReliabilityInsight.service_id == service_id)
        for row in db.scalars(stmt).all():
            items.append(
                _evidence_item(
                    entity_type="insight",
                    entity_id=row.id,
                    label=row.title,
                    summary=f"insight ({_ev(row.severity)})",
                    occurred_at=row.created_at,
                    service_id=row.service_id,
                    actor=str(row.created_by) if getattr(row, "created_by", None) else None,
                    provenance={"insight_type": _ev(getattr(row, "insight_type", None)), "status": _ev(row.status)},
                )
            )
    if incident_id is not None:
        items = [item for item in items if item["incident_id"] == incident_id]
    if from_dt is not None:
        items = [item for item in items if item["occurred_at"] >= from_dt]
    if to_dt is not None:
        items = [item for item in items if item["occurred_at"] <= to_dt]
    items.sort(key=lambda item: item["occurred_at"], reverse=True)
    return _page(items[offset : offset + limit], len(items), limit, offset)


_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def get_service_reliability(db: Session, org: uuid.UUID, service_id: uuid.UUID) -> dict[str, Any]:
    service = _get_service(db, org, service_id)
    profile = db.scalar(
        select(ServiceReliabilityProfile).where(
            ServiceReliabilityProfile.organization_id == org,
            ServiceReliabilityProfile.service_id == service_id,
        )
    )
    latest = _latest_snapshot(db, org, service_id)
    open_findings = db.scalar(
        select(func.count(ReliabilityFinding.id)).where(
            ReliabilityFinding.organization_id == org,
            ReliabilityFinding.service_id == service_id,
            ReliabilityFinding.status.in_(("open", "acknowledged", "risk_accepted")),
        )
    )
    controls = _control_items(db, org, service_id=service_id)
    objective = _objective_for_service(db, org, service, profile)
    return {
        "service_id": service.id,
        "service_name": service.name,
        "tier": _ev(getattr(service, "tier", None)),
        "profile": _profile_detail(db, org, profile) if profile else None,
        "latest_score": _serialize_snapshots(db, org, [latest])[0] if latest else None,
        "objective": objective,
        "controls": controls,
        "open_findings": int(open_findings or 0),
    }


def build_posture(db: Session, org: uuid.UUID) -> dict[str, Any]:
    now = _now()
    services = db.scalars(select(Service).where(Service.organization_id == org)).all()
    profiles = db.scalars(
        select(ServiceReliabilityProfile).where(ServiceReliabilityProfile.organization_id == org)
    ).all()
    profiled_ids = {p.service_id for p in profiles}
    critical_services = [s for s in services if _ev(getattr(s, "tier", None)) == "critical"]

    findings = db.scalars(
        select(ReliabilityFinding).where(ReliabilityFinding.organization_id == org)
    ).all()
    active_statuses = ("open", "acknowledged", "risk_accepted")
    active = [f for f in findings if _ev(f.status) in active_statuses]
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for f in active:
        by_severity[_ev(f.severity)] = by_severity.get(_ev(f.severity), 0) + 1
    for f in findings:
        by_status[_ev(f.status)] = by_status.get(_ev(f.status), 0) + 1
    top = sorted(
        active,
        key=lambda f: (_SEVERITY_RANK.get(_ev(f.severity), 9), -(f.last_seen_at.timestamp() if f.last_seen_at else 0)),
    )[:10]
    top_findings = [
        {
            "id": f.id,
            "finding_type": _ev(f.finding_type),
            "category": _ev(f.category),
            "severity": _ev(f.severity),
            "status": _ev(f.status),
            "title": f.title,
            "summary": f.summary,
            "service_id": f.service_id,
            "target_type": _ev(f.target_type),
            "target_ref": f.target_ref,
            "last_seen_at": f.last_seen_at,
        }
        for f in top
    ]

    snapshots = db.scalars(
        select(ResilienceScoreSnapshot).where(ResilienceScoreSnapshot.organization_id == org)
    ).all()
    latest_by_service: dict[uuid.UUID, ResilienceScoreSnapshot] = {}
    for snap in snapshots:
        current = latest_by_service.get(snap.service_id)
        if current is None or (snap.computed_at and current.computed_at and snap.computed_at > current.computed_at):
            latest_by_service[snap.service_id] = snap
    grades: dict[str, int] = {}
    scores: list[int] = []
    for snap in latest_by_service.values():
        grades[_ev(snap.grade)] = grades.get(_ev(snap.grade), 0) + 1
        scores.append(int(snap.overall_score))

    since = now - timedelta(days=7)
    backup_runs = db.scalars(
        select(BackupRun).where(BackupRun.organization_id == org, BackupRun.created_at >= since)
    ).all()
    backups_failing = sum(1 for r in backup_runs if _ev(r.status) == "failed")
    all_runs = db.scalars(select(BackupRun).where(BackupRun.organization_id == org)).all()
    succeeded = [r for r in all_runs if _ev(r.status) == "succeeded"]
    last_backup_success = max((r.completed_at for r in succeeded if r.completed_at), default=None)
    backup_policies = db.scalar(
        select(func.count(BackupPolicy.id)).where(BackupPolicy.organization_id == org)
    )

    drills = db.scalars(select(RecoveryDrill).where(RecoveryDrill.organization_id == org)).all()
    drill_status: dict[str, int] = {}
    for d in drills:
        drill_status[_ev(d.status)] = drill_status.get(_ev(d.status), 0) + 1
    drill_times = [d.completed_at or d.started_at for d in drills if (d.completed_at or d.started_at)]
    drill_passed = sum(
        1 for d in drills if _ev(d.status) == "passed" or bool(d.objective_met)
    )

    control_rows = db.scalars(
        select(ServiceResilienceControl).where(ServiceResilienceControl.organization_id == org)
    ).all()
    control_status: dict[str, int] = {}
    for c in control_rows:
        control_status[_ev(c.assessment_status)] = control_status.get(_ev(c.assessment_status), 0) + 1

    objectives = _objective_items(db, org)
    objective_compliance: dict[str, int] = {}
    for obj in objectives:
        objective_compliance[obj["compliance"]] = objective_compliance.get(obj["compliance"], 0) + 1

    data_gaps: list[str] = []
    missing_profiles = [s.id for s in services if s.id not in profiled_ids]
    if missing_profiles:
        data_gaps.append("services_without_profile")
    if not snapshots:
        data_gaps.append("no_resilience_scores")
    if not backup_policies:
        data_gaps.append("no_backup_policies")
    if not drills:
        data_gaps.append("no_recovery_drills")
    if not control_rows:
        data_gaps.append("no_resilience_controls")
    if any(obj["measurement_stale"] for obj in objectives):
        data_gaps.append("stale_rto_rpo_measurements")

    return {
        "generated_at": now,
        "simulated": False,
        "services_total": len(services),
        "services_profiled": len(profiled_ids),
        "profiles_missing": missing_profiles,
        "critical_services": len(critical_services),
        "critical_services_profiled": sum(1 for s in critical_services if s.id in profiled_ids),
        "open_findings": len(active),
        "critical_findings": by_severity.get("critical", 0),
        "high_findings": by_severity.get("high", 0),
        "findings_by_severity": by_severity,
        "findings_by_status": by_status,
        "top_findings": top_findings,
        "scores": {
            "total": len(snapshots),
            "services_scored": len(latest_by_service),
            "average_score": round(sum(scores) / len(scores), 1) if scores else None,
            "grade_distribution": grades,
        },
        "backup_policies": int(backup_policies or 0),
        "backups_failing": backups_failing,
        "backup_runs_7d": len(backup_runs),
        "last_backup_success_at": last_backup_success,
        "drills_total": len(drills),
        "drills_passed": drill_passed,
        "drill_status": drill_status,
        "last_drill_at": max(drill_times) if drill_times else None,
        "controls": {
            "total": len(control_rows),
            "by_status": control_status,
        },
        "objectives": {
            "total": len(objectives),
            "by_compliance": objective_compliance,
        },
        "data_gaps": data_gaps,
    }


def reliability_overview(db: Session, org: uuid.UUID) -> dict[str, Any]:
    posture = build_posture(db, org)
    recent_analyses = list_analyses(db, org, limit=5)["items"]
    return {
        **posture,
        "recent_analyses": [
            {
                "id": a["id"],
                "analysis_type": a["analysis_type"],
                "status": a["status"],
                "created_at": a["created_at"],
                "completed_at": a["completed_at"],
            }
            for a in recent_analyses
        ],
    }


def posture_report(db: Session, org: uuid.UUID) -> dict[str, Any]:
    posture = build_posture(db, org)
    findings = list_findings(db, org, limit=200)["items"]
    controls = list_service_controls(db, org, limit=200)["items"]
    recommendations = [
        {
            "service_id": c["service_id"],
            "control_type": c["control_type"],
            "target_ref": c["target_ref"],
            "assessment_status": c["assessment_status"],
            "recommendation": c["recommendation"],
        }
        for c in controls
        if c["assessment_status"] in ("gap", "unknown")
    ]
    return {
        **posture,
        "findings": findings,
        "controls": controls,
        "recommendations": recommendations,
    }
