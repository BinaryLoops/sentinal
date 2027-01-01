from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import (
    ControlObservationSource,
    RecoveryPattern,
    ReliabilityAnalysisStatus,
    ReliabilityAnalysisType,
    ReliabilityFindingCategory,
    ReliabilityFindingSeverity,
    ReliabilityFindingSourceType,
    ReliabilityFindingStatus,
    ReliabilityFindingTargetType,
    ReliabilityFindingType,
    ResilienceConfidence,
    ResilienceControlStatus,
    ResilienceControlType,
    ResilienceGrade,
    ServiceTier,
)
from app.schemas.common import ORMModel

MANUAL_FINDING_TYPES = {
    ReliabilityFindingType.backup_coverage_gap,
    ReliabilityFindingType.evidence_gap,
    ReliabilityFindingType.dr_plan_missing,
    ReliabilityFindingType.restore_validation_missing,
    ReliabilityFindingType.unmonitored_service,
    ReliabilityFindingType.resilience_control_gap,
    ReliabilityFindingType.resilience_control_unknown,
    ReliabilityFindingType.rto_rpo_objective_missed,
    ReliabilityFindingType.rpo_exceeds_rto,
}


class ProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_id: uuid.UUID
    criticality: ServiceTier
    recovery_pattern: RecoveryPattern
    rto_minutes: int = Field(ge=1)
    rpo_minutes: int = Field(ge=0)
    business_function: str | None = Field(default=None, max_length=4000)
    business_impact_description: str | None = Field(default=None, max_length=4000)
    is_tier_default: bool = False
    slo_id: uuid.UUID | None = None
    owner: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=4000)
    change_summary: str | None = Field(default=None, max_length=400)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criticality: ServiceTier
    recovery_pattern: RecoveryPattern
    rto_minutes: int = Field(ge=1)
    rpo_minutes: int = Field(ge=0)
    business_function: str | None = Field(default=None, max_length=4000)
    business_impact_description: str | None = Field(default=None, max_length=4000)
    is_tier_default: bool = False
    slo_id: uuid.UUID | None = None
    owner: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=4000)
    expected_version: int = Field(ge=1)
    change_summary: str | None = Field(default=None, max_length=400)


class ProfileVersionRead(ORMModel):
    id: uuid.UUID
    profile_id: uuid.UUID
    service_id: uuid.UUID
    version: int
    snapshot: dict[str, Any]
    changed_by: uuid.UUID | None
    change_summary: str | None
    created_at: datetime


class ProfileRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    criticality: ServiceTier
    recovery_pattern: RecoveryPattern
    rto_minutes: int
    rpo_minutes: int
    business_function: str | None
    business_impact_description: str | None
    is_tier_default: bool
    slo_id: uuid.UUID | None
    owner: str | None
    notes: str | None
    version: int
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    service_name: str | None = None
    latest_score: dict[str, Any] | None = None
    open_findings: int = 0


class AnalysisCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_type: ReliabilityAnalysisType
    service_id: uuid.UUID | None = None
    target_instance: str | None = Field(default=None, max_length=160)
    failure_domain: str | None = Field(default=None, max_length=160)
    max_depth: int = Field(default=8, ge=1, le=8)
    persist_findings: bool = True
    idempotency_key: str | None = Field(default=None, max_length=160)


class AnalysisRead(ORMModel):
    id: uuid.UUID
    analysis_type: ReliabilityAnalysisType
    status: ReliabilityAnalysisStatus
    service_id: uuid.UUID | None
    target_type: str | None
    target_ref: str | None
    parameters: dict[str, Any] = Field(default_factory=dict)
    engine_version: str | None
    inputs_fingerprint: str | None
    result: dict[str, Any] | None
    findings_created: int
    findings_updated: int
    stale_candidate_count: int
    error_message: str | None
    requested_by: uuid.UUID | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class FindingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_type: ReliabilityFindingType
    severity: ReliabilityFindingSeverity
    title: str = Field(min_length=1, max_length=240)
    summary: str = Field(min_length=1, max_length=4000)
    target_type: ReliabilityFindingTargetType
    target_ref: str = Field(min_length=1, max_length=200)
    service_id: uuid.UUID | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    data_gaps: list[str] = Field(default_factory=list)
    idempotency_key: str | None = Field(default=None, max_length=160)

    @field_validator("finding_type")
    @classmethod
    def _manual_eligible(cls, value: ReliabilityFindingType) -> ReliabilityFindingType:
        if value not in MANUAL_FINDING_TYPES:
            raise ValueError(f"Finding type '{value.value}' cannot be created manually")
        return value


class FindingNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=160)


class FindingResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_note: str = Field(min_length=1, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=160)


class FindingRiskAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)
    until: datetime
    idempotency_key: str | None = Field(default=None, max_length=160)


class FindingLinkIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: uuid.UUID
    idempotency_key: str | None = Field(default=None, max_length=160)


class FindingRead(ORMModel):
    id: uuid.UUID
    fingerprint: str
    finding_type: ReliabilityFindingType
    category: ReliabilityFindingCategory
    severity: ReliabilityFindingSeverity
    severity_rationale: str | None
    title: str
    summary: str
    target_type: ReliabilityFindingTargetType
    target_ref: str
    service_id: uuid.UUID | None
    service_name: str | None = None
    source_type: ReliabilityFindingSourceType
    source_id: uuid.UUID | None
    status: ReliabilityFindingStatus
    evidence: dict[str, Any]
    data_gaps: list[str]
    first_seen_at: datetime
    last_seen_at: datetime
    occurrence_count: int
    acknowledged_by: uuid.UUID | None
    acknowledged_at: datetime | None
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    resolution_note: str | None
    risk_accepted_by: uuid.UUID | None
    risk_accepted_at: datetime | None
    risk_accepted_until: datetime | None
    risk_acceptance_reason: str | None
    created_at: datetime
    updated_at: datetime
    already_in_state: bool | None = None


class ScoreComputeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_ids: list[uuid.UUID] | None = None
    force: bool = False
    idempotency_key: str | None = Field(default=None, max_length=160)


class ScoreSnapshotRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    service_name: str | None = None
    method_version: str
    overall_score: int
    grade: ResilienceGrade
    confidence: ResilienceConfidence
    estimate: bool = True
    subscores: dict[str, int]
    weights: dict[str, int]
    inputs: dict[str, Any]
    data_gaps: list[str]
    trigger: str
    computed_at: datetime


class ControlUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    control_type: ResilienceControlType
    target_ref: str = Field(default="", max_length=160)
    expectation: dict[str, Any] = Field(default_factory=dict)
    observed_value: dict[str, Any] | None = None
    observation_source: ControlObservationSource = ControlObservationSource.unknown
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommendation_applied: bool = False
    applied_evidence: dict[str, Any] | None = None
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("expectation", "evidence", "applied_evidence")
    @classmethod
    def _bounded(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is not None and len(json.dumps(value, default=str)) > 64 * 1024:
            raise ValueError("Payload must be <= 64 KB")
        return value


class ControlRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    control_type: ResilienceControlType
    target_ref: str
    expectation: dict[str, Any]
    observed_value: dict[str, Any] | None
    observation_source: ControlObservationSource
    assessment_status: ResilienceControlStatus
    recommendation: str | None
    recommended_config: dict[str, Any] | None
    recommendation_applied: bool
    applied_by: uuid.UUID | None
    applied_at: datetime | None
    applied_evidence: dict[str, Any] | None
    evidence: dict[str, Any]
    assessed_by: uuid.UUID | None
    assessed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class ObjectiveRead(BaseModel):
    service_id: uuid.UUID
    service_name: str
    criticality: ServiceTier | None
    business_function: str | None
    business_impact_description: str | None
    rto_target_minutes: int | None
    rpo_target_minutes: int | None
    is_tier_default: bool
    achieved_rto_minutes: float | None
    achieved_rpo_minutes: float | None
    measurement_source: dict[str, Any] | None
    compliance: str
    measurement_stale: bool
    data_gaps: list[str]
    profile_updated_at: datetime | None


class ObjectiveTrendPoint(BaseModel):
    occurred_at: datetime | None
    source_type: str
    source_id: str
    rto_achieved_minutes: float | None
    rpo_achieved_minutes: float | None
    rto_target_minutes: int | None
    rpo_target_minutes: int | None
    objective_met: bool | None
    status: str


class ObjectiveTrendRead(BaseModel):
    service_id: uuid.UUID
    rto_target_minutes: int | None
    rpo_target_minutes: int | None
    compliance: str
    points: list[ObjectiveTrendPoint]


class EvidenceItem(BaseModel):
    entity_type: str
    entity_id: str
    label: str
    summary: str
    service_id: uuid.UUID | None
    incident_id: uuid.UUID | None
    actor: str | None
    occurred_at: datetime
    provenance: dict[str, Any]
