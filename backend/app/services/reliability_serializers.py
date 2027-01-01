from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.reliability import (
    ReliabilityFinding,
    ResilienceScoreSnapshot,
    ServiceReliabilityProfile,
)
from app.models.service import Service


def service_names(db: Session, organization_id: uuid.UUID, service_ids) -> dict[uuid.UUID, str]:
    ids = {sid for sid in service_ids if sid is not None}
    if not ids:
        return {}
    rows = db.execute(
        select(Service.id, Service.name).where(
            Service.organization_id == organization_id, Service.id.in_(ids)
        )
    ).all()
    return {row[0]: row[1] for row in rows}


def score_snapshot_dict(row: ResilienceScoreSnapshot, service_name: str | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "service_id": row.service_id,
        "service_name": service_name,
        "method_version": row.method_version,
        "overall_score": row.overall_score,
        "grade": row.grade,
        "confidence": row.confidence,
        "estimate": True,
        "subscores": row.subscores or {},
        "weights": row.weights or {},
        "inputs": row.inputs or {},
        "data_gaps": row.data_gaps or [],
        "trigger": row.trigger,
        "computed_at": row.computed_at,
    }


def latest_snapshot(db: Session, organization_id: uuid.UUID, service_id: uuid.UUID) -> ResilienceScoreSnapshot | None:
    return db.scalar(
        select(ResilienceScoreSnapshot)
        .where(
            ResilienceScoreSnapshot.organization_id == organization_id,
            ResilienceScoreSnapshot.service_id == service_id,
        )
        .order_by(ResilienceScoreSnapshot.computed_at.desc(), ResilienceScoreSnapshot.id.desc())
        .limit(1)
    )


def open_findings_count(db: Session, organization_id: uuid.UUID, service_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(ReliabilityFinding)
            .where(
                ReliabilityFinding.organization_id == organization_id,
                ReliabilityFinding.service_id == service_id,
                ReliabilityFinding.status.in_(["open", "acknowledged", "risk_accepted"]),
            )
        )
        or 0
    )


def profile_dict(
    db: Session,
    organization_id: uuid.UUID,
    profile: ServiceReliabilityProfile,
    *,
    name: str | None = None,
    include_detail: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": profile.id,
        "service_id": profile.service_id,
        "criticality": profile.criticality,
        "recovery_pattern": profile.recovery_pattern,
        "rto_minutes": profile.rto_minutes,
        "rpo_minutes": profile.rpo_minutes,
        "business_function": profile.business_function,
        "business_impact_description": profile.business_impact_description,
        "is_tier_default": bool(profile.is_tier_default),
        "slo_id": profile.slo_id,
        "owner": profile.owner,
        "notes": profile.notes,
        "version": profile.version,
        "created_by": profile.created_by,
        "updated_by": profile.updated_by,
        "created_at": profile.created_at,
        "updated_at": profile.updated_at,
        "service_name": name,
        "latest_score": None,
        "open_findings": 0,
    }
    if include_detail:
        snapshot = latest_snapshot(db, organization_id, profile.service_id)
        if snapshot is not None:
            payload["latest_score"] = score_snapshot_dict(snapshot, name)
        payload["open_findings"] = open_findings_count(db, organization_id, profile.service_id)
    return payload


def finding_dict(row: ReliabilityFinding, service_name: str | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "fingerprint": row.fingerprint,
        "finding_type": row.finding_type,
        "category": row.category,
        "severity": row.severity,
        "severity_rationale": row.severity_rationale,
        "title": row.title,
        "summary": row.summary,
        "target_type": row.target_type,
        "target_ref": row.target_ref,
        "service_id": row.service_id,
        "service_name": service_name,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "status": row.status,
        "evidence": row.evidence or {},
        "data_gaps": row.data_gaps or [],
        "first_seen_at": row.first_seen_at,
        "last_seen_at": row.last_seen_at,
        "occurrence_count": row.occurrence_count,
        "acknowledged_by": row.acknowledged_by,
        "acknowledged_at": row.acknowledged_at,
        "resolved_by": row.resolved_by,
        "resolved_at": row.resolved_at,
        "resolution_note": row.resolution_note,
        "risk_accepted_by": row.risk_accepted_by,
        "risk_accepted_at": row.risk_accepted_at,
        "risk_accepted_until": row.risk_accepted_until,
        "risk_acceptance_reason": row.risk_acceptance_reason,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
