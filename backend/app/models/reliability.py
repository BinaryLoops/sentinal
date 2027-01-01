"""Milestone 16: reliability, resilience, disaster recovery and recovery readiness models."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    BackupPolicyStatus,
    BackupRunStatus,
    BackupRunTrigger,
    BackupTargetType,
    BackupType,
    BackupVerificationMethod,
    BackupVerificationState,
    BackupVerificationType,
    BackupVerificationVerdict,
    ControlObservationSource,
    DRPlanStatus,
    DrillStatus,
    DrillType,
    ExperimentApprovalPolicy,
    ExperimentStatus,
    InsightStatus,
    InsightType,
    RecoveryExecutionMode,
    RecoveryExecutionStatus,
    RecoveryPattern,
    RecoveryPlanStatus,
    RecoveryStepOutcome,
    RecoveryStepStatus,
    RecoveryStepType,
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
    ResilienceExperimentType,
    ResilienceGrade,
    RestoreValidationStatus,
    ServiceTier,
    str_enum,
)
from app.reliability.constants import (
    ANALYSIS_ENGINE_VERSION,
    DEFAULT_DRILL_CADENCE_DAYS,
    DEFAULT_GRACE_MINUTES,
    SCORE_METHOD_VERSION,
)

class ServiceReliabilityProfile(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "service_reliability_profiles"
    __table_args__ = (
        UniqueConstraint("organization_id", "service_id", name="uq_service_reliability_profiles_org_service"),
        CheckConstraint("rto_minutes >= 1", name="rto_positive"),
        CheckConstraint("rpo_minutes >= 0", name="rpo_non_negative"),
        Index("ix_service_reliability_profiles_org_criticality", "organization_id", "criticality"),
        Index(
            "uq_service_reliability_profiles_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False
    )
    criticality: Mapped[ServiceTier] = mapped_column(str_enum(ServiceTier), nullable=False)
    recovery_pattern: Mapped[RecoveryPattern] = mapped_column(
        str_enum(RecoveryPattern), nullable=False, default=RecoveryPattern.backup_restore
    )
    rto_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rpo_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    business_function: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    business_impact_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_tier_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    slo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("slos.id", ondelete="SET NULL"), nullable=True
    )
    owner: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ServiceReliabilityProfileVersion(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "service_reliability_profile_versions"
    __table_args__ = (
        UniqueConstraint(
            "profile_id", "version", name="uq_service_reliability_profile_versions_profile_version"
        ),
        Index(
            "ix_service_reliability_profile_versions_org_service_created",
            "organization_id",
            "service_id",
            text("created_at DESC"),
        ),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_reliability_profiles.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    changed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    change_summary: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ReliabilityAnalysis(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "reliability_analyses"
    __table_args__ = (
        Index(
            "uq_reliability_analyses_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_reliability_analyses_org_type_created",
            "organization_id",
            "analysis_type",
            text("created_at DESC"),
        ),
        Index(
            "ix_reliability_analyses_org_service_created",
            "organization_id",
            "service_id",
            text("created_at DESC"),
        ),
    )

    analysis_type: Mapped[ReliabilityAnalysisType] = mapped_column(
        str_enum(ReliabilityAnalysisType), nullable=False
    )
    status: Mapped[ReliabilityAnalysisStatus] = mapped_column(
        str_enum(ReliabilityAnalysisStatus), nullable=False, default=ReliabilityAnalysisStatus.queued
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, default="organization")
    target_ref: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    engine_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ANALYSIS_ENGINE_VERSION
    )
    inputs_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    findings_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    findings_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stale_candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ReliabilityFinding(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "reliability_findings"
    __table_args__ = (
        UniqueConstraint("organization_id", "fingerprint", name="uq_reliability_findings_org_fingerprint"),
        CheckConstraint(
            "status <> 'risk_accepted' OR risk_accepted_until IS NOT NULL",
            name="risk_acceptance_until",
        ),
        Index("ix_reliability_findings_org_status_severity", "organization_id", "status", "severity"),
        Index("ix_reliability_findings_org_service_status", "organization_id", "service_id", "status"),
        Index("ix_reliability_findings_org_target", "organization_id", "target_type", "target_ref"),
        Index(
            "ix_reliability_findings_org_last_seen",
            "organization_id",
            text("last_seen_at DESC"),
        ),
        Index(
            "uq_reliability_findings_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_reliability_findings_org_last_idempotency",
            "organization_id",
            "last_idempotency_key",
            unique=True,
            postgresql_where=text("last_idempotency_key IS NOT NULL"),
        ),
    )

    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    finding_type: Mapped[ReliabilityFindingType] = mapped_column(
        str_enum(ReliabilityFindingType), nullable=False
    )
    category: Mapped[ReliabilityFindingCategory] = mapped_column(
        str_enum(ReliabilityFindingCategory), nullable=False
    )
    severity: Mapped[ReliabilityFindingSeverity] = mapped_column(
        str_enum(ReliabilityFindingSeverity), nullable=False
    )
    severity_rationale: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    target_type: Mapped[ReliabilityFindingTargetType] = mapped_column(
        str_enum(ReliabilityFindingTargetType), nullable=False
    )
    target_ref: Mapped[str] = mapped_column(String(160), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    source_type: Mapped[ReliabilityFindingSourceType] = mapped_column(
        str_enum(ReliabilityFindingSourceType), nullable=False
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    status: Mapped[ReliabilityFindingStatus] = mapped_column(
        str_enum(ReliabilityFindingStatus), nullable=False, default=ReliabilityFindingStatus.open
    )
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    data_gaps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    risk_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    risk_accepted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    risk_acceptance_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ResilienceScoreSnapshot(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "resilience_score_snapshots"
    __table_args__ = (
        CheckConstraint(
            "overall_score BETWEEN 0 AND 100", name="score_range"
        ),
        Index(
            "ix_resilience_score_snapshots_org_service_computed",
            "organization_id",
            "service_id",
            text("computed_at DESC"),
        ),
        Index(
            "ix_resilience_score_snapshots_org_computed",
            "organization_id",
            text("computed_at DESC"),
        ),
        Index(
            "uq_resilience_score_snapshots_org_service_idempotency",
            "organization_id",
            "service_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False
    )
    method_version: Mapped[str] = mapped_column(String(32), nullable=False, default=SCORE_METHOD_VERSION)
    overall_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    grade: Mapped[ResilienceGrade] = mapped_column(str_enum(ResilienceGrade), nullable=False)
    confidence: Mapped[ResilienceConfidence] = mapped_column(
        str_enum(ResilienceConfidence), nullable=False, default=ResilienceConfidence.normal
    )
    subscores: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    weights: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    data_gaps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    inputs_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reliability_analyses.id", ondelete="SET NULL"), nullable=True
    )
    trigger: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DRPlan(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "dr_plans"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_dr_plans_org_name"),
        CheckConstraint("rto_minutes >= 1", name="rto_positive"),
        CheckConstraint("rpo_minutes >= 0", name="rpo_non_negative"),
        Index("ix_dr_plans_org_status", "organization_id", "status"),
        Index("ix_dr_plans_org_review_due", "organization_id", "review_due_at"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[DRPlanStatus] = mapped_column(
        str_enum(DRPlanStatus), nullable=False, default=DRPlanStatus.draft
    )
    recovery_pattern: Mapped[RecoveryPattern] = mapped_column(
        str_enum(RecoveryPattern), nullable=False
    )
    primary_site: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    recovery_site: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    rto_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rpo_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    activation_criteria: Mapped[str] = mapped_column(Text, nullable=False, default="")
    runbook_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_dependencies: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    owner: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    approved_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "dr_plan_versions.id",
            name="fk_dr_plans_approved_version_id_dr_plan_versions",
            ondelete="SET NULL",
            use_alter=True,
        ),
        nullable=True,
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    drill_cadence_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_DRILL_CADENCE_DAYS
    )
    last_drill_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class DRPlanService(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "dr_plan_services"
    __table_args__ = (
        UniqueConstraint("dr_plan_id", "service_id", name="uq_dr_plan_services_plan_service"),
        Index("ix_dr_plan_services_org_service", "organization_id", "service_id"),
    )

    dr_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dr_plans.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False
    )
    role_in_plan: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DRPlanVersion(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "dr_plan_versions"
    __table_args__ = (
        UniqueConstraint("dr_plan_id", "version", name="uq_dr_plan_versions_plan_version"),
        Index(
            "ix_dr_plan_versions_org_plan_approved",
            "organization_id",
            "dr_plan_id",
            text("approved_at DESC"),
        ),
    )

    dr_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dr_plans.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    change_summary: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class RecoveryDrill(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "recovery_drills"
    __table_args__ = (
        Index("ix_recovery_drills_org_status_scheduled", "organization_id", "status", "scheduled_for"),
        Index(
            "ix_recovery_drills_org_plan_completed",
            "organization_id",
            "dr_plan_id",
            text("completed_at DESC"),
        ),
        Index(
            "ix_recovery_drills_org_service_completed",
            "organization_id",
            "service_id",
            text("completed_at DESC"),
        ),
    )

    dr_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dr_plans.id", ondelete="SET NULL"), nullable=True
    )
    dr_plan_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dr_plan_versions.id", ondelete="SET NULL"), nullable=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    drill_type: Mapped[DrillType] = mapped_column(str_enum(DrillType), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[DrillStatus] = mapped_column(
        str_enum(DrillStatus), nullable=False, default=DrillStatus.scheduled
    )
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scenario: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rto_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpo_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rto_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpo_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    objective_met: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    measured_by: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    outcome_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    observations: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    performed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class BackupPolicy(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "backup_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_backup_policies_org_name"),
        CheckConstraint("retention_days >= 1", name="retention_positive"),
        CheckConstraint("keep_minimum_count >= 0", name="keep_minimum_non_negative"),
        CheckConstraint("rpo_minutes >= 1", name="rpo_positive"),
        CheckConstraint(
            "verification_max_age_minutes >= 1",
            name="verification_age_positive",
        ),
        CheckConstraint("grace_minutes >= 0", name="grace_non_negative"),
        Index("ix_backup_policies_org_status", "organization_id", "status"),
        Index("ix_backup_policies_org_next_expected", "organization_id", "next_expected_at"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    target_type: Mapped[BackupTargetType] = mapped_column(str_enum(BackupTargetType), nullable=False)
    twin_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("twin_resources.id", ondelete="SET NULL"), nullable=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    target_locator: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True
    )
    backup_type: Mapped[BackupType] = mapped_column(
        str_enum(BackupType), nullable=False, default=BackupType.full
    )
    schedule_cron: Mapped[str] = mapped_column(String(64), nullable=False)
    schedule_timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    keep_minimum_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rpo_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    verification_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    verification_max_age_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    encryption_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    grace_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_GRACE_MINUTES
    )
    status: Mapped[BackupPolicyStatus] = mapped_column(
        str_enum(BackupPolicyStatus), nullable=False, default=BackupPolicyStatus.active
    )
    next_expected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class BackupRun(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "backup_runs"
    __table_args__ = (
        Index(
            "uq_backup_runs_policy_scheduled",
            "policy_id",
            "scheduled_for",
            unique=True,
            postgresql_where=text("scheduled_for IS NOT NULL"),
        ),
        Index(
            "uq_backup_runs_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        CheckConstraint(
            "checksum_sha256 IS NULL OR checksum_sha256 ~ '^[0-9a-f]{64}$'",
            name="checksum_format",
        ),
        CheckConstraint(
            "completed_at IS NULL OR started_at IS NULL OR completed_at >= started_at",
            name="completed_after_started",
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="duration_non_negative",
        ),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="size_non_negative"),
        Index(
            "ix_backup_runs_org_policy_status_scheduled",
            "organization_id",
            "policy_id",
            "status",
            text("scheduled_for DESC"),
        ),
        Index("ix_backup_runs_org_status_verification_due", "organization_id", "status", "verification_due_at"),
        Index("ix_backup_runs_org_retention_expires", "organization_id", "retention_expires_at"),
    )

    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("backup_policies.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[BackupRunStatus] = mapped_column(
        str_enum(BackupRunStatus), nullable=False, default=BackupRunStatus.scheduled
    )
    trigger: Mapped[BackupRunTrigger] = mapped_column(
        str_enum(BackupRunTrigger), nullable=False, default=BackupRunTrigger.schedule
    )
    backup_type: Mapped[BackupType] = mapped_column(str_enum(BackupType), nullable=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    artifact_uri: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_ref: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    verification_state: Mapped[BackupVerificationState] = mapped_column(
        str_enum(BackupVerificationState),
        nullable=False,
        default=BackupVerificationState.not_required,
    )
    verification_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retention_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class BackupVerification(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "backup_verifications"
    __table_args__ = (
        Index(
            "uq_backup_verifications_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_backup_verifications_org_run_created",
            "organization_id",
            "backup_run_id",
            text("created_at DESC"),
        ),
    )

    backup_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("backup_runs.id", ondelete="CASCADE"), nullable=False
    )
    verification_type: Mapped[BackupVerificationType] = mapped_column(
        str_enum(BackupVerificationType), nullable=False
    )
    method: Mapped[BackupVerificationMethod] = mapped_column(
        str_enum(BackupVerificationMethod), nullable=False
    )
    verdict: Mapped[BackupVerificationVerdict] = mapped_column(
        str_enum(BackupVerificationVerdict), nullable=False
    )
    checksum_observed: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    performed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class RestoreValidation(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "restore_validations"
    __table_args__ = (
        Index(
            "uq_restore_validations_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_restore_validations_org_status_created",
            "organization_id",
            "status",
            text("created_at DESC"),
        ),
        Index("ix_restore_validations_org_run", "organization_id", "backup_run_id"),
    )

    backup_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("backup_runs.id", ondelete="SET NULL"), nullable=True
    )
    backup_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("backup_policies.id", ondelete="SET NULL"), nullable=True
    )
    drill_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recovery_drills.id", ondelete="SET NULL"), nullable=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[RestoreValidationStatus] = mapped_column(
        str_enum(RestoreValidationStatus), nullable=False, default=RestoreValidationStatus.queued
    )
    isolated_target: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consistent_point_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rto_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpo_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rto_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpo_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    objective_met: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    validation_checks: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    results: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    performed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class RecoveryPlan(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "recovery_plans"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_recovery_plans_org_name"),
        Index("ix_recovery_plans_org_status", "organization_id", "status"),
    )

    dr_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dr_plans.id", ondelete="SET NULL"), nullable=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[RecoveryPlanStatus] = mapped_column(
        str_enum(RecoveryPlanStatus), nullable=False, default=RecoveryPlanStatus.draft
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    estimated_rto_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_rpo_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    activation_conditions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class RecoveryStep(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "recovery_steps"
    __table_args__ = (
        UniqueConstraint("recovery_plan_id", "step_order", name="uq_recovery_steps_plan_order"),
        CheckConstraint("step_order >= 1", name="order_positive"),
        CheckConstraint(
            "expected_duration_minutes >= 0", name="duration_non_negative"
        ),
        Index("ix_recovery_steps_org_plan", "organization_id", "recovery_plan_id"),
    )

    recovery_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recovery_plans.id", ondelete="CASCADE"), nullable=False
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    step_type: Mapped[RecoveryStepType] = mapped_column(str_enum(RecoveryStepType), nullable=False)
    depends_on: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    expected_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_optional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_automated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    assignee_role: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    required_permission: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    validation_criteria: Mapped[str] = mapped_column(Text, nullable=False, default="")
    linked_remediation_action_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_actions.id", ondelete="SET NULL"), nullable=True
    )
    linked_command_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_templates.id", ondelete="SET NULL"), nullable=True
    )
    captures_data_point: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class RecoveryExecution(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "recovery_executions"
    __table_args__ = (
        Index(
            "uq_recovery_executions_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        CheckConstraint(
            "approved_by IS NULL OR started_by IS NULL OR approved_by <> started_by",
            name="no_self_approval",
        ),
        Index("ix_recovery_executions_org_incident", "organization_id", "incident_id"),
        Index("ix_recovery_executions_org_status", "organization_id", "status"),
        Index("ix_recovery_executions_org_drill", "organization_id", "drill_id"),
    )

    recovery_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recovery_plans.id", ondelete="RESTRICT"), nullable=False
    )
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    drill_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recovery_drills.id", ondelete="SET NULL"), nullable=True
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True
    )
    mode: Mapped[RecoveryExecutionMode] = mapped_column(
        str_enum(RecoveryExecutionMode), nullable=False, default=RecoveryExecutionMode.guided_manual
    )
    status: Mapped[RecoveryExecutionStatus] = mapped_column(
        str_enum(RecoveryExecutionStatus), nullable=False, default=RecoveryExecutionStatus.planned
    )
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    abort_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    current_step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recovery_steps.id", ondelete="SET NULL"), nullable=True
    )
    rto_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpo_target_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rto_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpo_achieved_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    objective_met: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class RecoveryStepExecution(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "recovery_step_executions"
    __table_args__ = (
        UniqueConstraint(
            "execution_id", "step_id", name="uq_recovery_step_executions_exec_step"
        ),
        Index("ix_recovery_step_executions_org_exec_order", "organization_id", "execution_id", "step_order"),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recovery_executions.id", ondelete="CASCADE"), nullable=False
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recovery_steps.id", ondelete="SET NULL"), nullable=True
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    step_name: Mapped[str] = mapped_column(String(160), nullable=False)
    step_type: Mapped[RecoveryStepType] = mapped_column(str_enum(RecoveryStepType), nullable=False)
    depends_on: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    is_optional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[RecoveryStepStatus] = mapped_column(
        str_enum(RecoveryStepStatus), nullable=False, default=RecoveryStepStatus.pending
    )
    outcome: Mapped[RecoveryStepOutcome | None] = mapped_column(
        str_enum(RecoveryStepOutcome), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")


class ServiceResilienceControl(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "service_resilience_controls"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "service_id",
            "control_type",
            "target_ref",
            name="uq_service_resilience_controls_org_service_type_target",
        ),
        CheckConstraint(
            "NOT recommendation_applied OR applied_evidence IS NOT NULL",
            name="applied_evidence",
        ),
        CheckConstraint(
            "NOT recommendation_applied OR applied_by IS NOT NULL",
            name="applied_actor",
        ),
        Index(
            "ix_service_resilience_controls_org_service_status",
            "organization_id",
            "service_id",
            "assessment_status",
        ),
        Index(
            "uq_service_resilience_controls_org_last_idempotency",
            "organization_id",
            "last_idempotency_key",
            unique=True,
            postgresql_where=text("last_idempotency_key IS NOT NULL"),
        ),
    )

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False
    )
    control_type: Mapped[ResilienceControlType] = mapped_column(
        str_enum(ResilienceControlType), nullable=False
    )
    target_ref: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    expectation: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    observed_value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    observation_source: Mapped[ControlObservationSource] = mapped_column(
        str_enum(ControlObservationSource), nullable=False, default=ControlObservationSource.unknown
    )
    assessment_status: Mapped[ResilienceControlStatus] = mapped_column(
        str_enum(ResilienceControlStatus), nullable=False, default=ResilienceControlStatus.unknown
    )
    recommendation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    recommendation_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    applied_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_evidence: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    assessed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_idempotency_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ResilienceExperiment(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "resilience_experiments"
    __table_args__ = (
        CheckConstraint("simulated IS TRUE", name="simulation_only"),
        CheckConstraint(
            "approved_by IS NULL OR requested_by IS NULL OR approved_by <> requested_by",
            name="no_self_approval",
        ),
        CheckConstraint(
            "blast_radius_limit ? 'max_nodes' AND blast_radius_limit ? 'max_critical_services'",
            name="blast_radius",
        ),
        Index(
            "uq_resilience_experiments_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_resilience_experiments_org_status", "organization_id", "status"),
        Index("ix_resilience_experiments_org_service", "organization_id", "service_id"),
        Index("ix_resilience_experiments_org_type", "organization_id", "experiment_type"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    experiment_type: Mapped[ResilienceExperimentType] = mapped_column(
        str_enum(ResilienceExperimentType), nullable=False
    )
    fault_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_instance: Mapped[str] = mapped_column(String(160), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    dr_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dr_plans.id", ondelete="SET NULL"), nullable=True
    )
    drill_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recovery_drills.id", ondelete="SET NULL"), nullable=True
    )
    scope: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    preconditions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    blast_radius_limit: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    approval_policy: Mapped[ExperimentApprovalPolicy] = mapped_column(
        str_enum(ExperimentApprovalPolicy),
        nullable=False,
        default=ExperimentApprovalPolicy.operate_sufficient_simulation,
    )
    status: Mapped[ExperimentStatus] = mapped_column(
        str_enum(ExperimentStatus), nullable=False, default=ExperimentStatus.draft
    )
    abort_conditions: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    recovery_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    recovery_verification: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    abort_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    failure_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class ResilienceExperimentEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "resilience_experiment_events"
    __table_args__ = (
        UniqueConstraint("experiment_id", "seq", name="uq_resilience_experiment_events_experiment_seq"),
        Index(
            "ix_resilience_experiment_events_org_experiment_seq",
            "organization_id",
            "experiment_id",
            "seq",
        ),
    )

    experiment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resilience_experiments.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ReliabilityInsight(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "reliability_insights"
    __table_args__ = (
        Index(
            "uq_reliability_insights_org_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_reliability_insights_org_type_created",
            "organization_id",
            "insight_type",
            text("created_at DESC"),
        ),
        Index(
            "ix_reliability_insights_org_service_created",
            "organization_id",
            "service_id",
            text("created_at DESC"),
        ),
        CheckConstraint(
            "status <> 'completed' OR narrative <> '' OR jsonb_array_length(recommendations) > 0",
            name="completed_has_output",
        ),
    )

    insight_type: Mapped[InsightType] = mapped_column(str_enum(InsightType), nullable=False)
    status: Mapped[InsightStatus] = mapped_column(
        str_enum(InsightStatus), nullable=False, default=InsightStatus.queued
    )
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_ref: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    deterministic_facts: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    narrative: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommendations: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    uncertainty: Mapped[str] = mapped_column(Text, nullable=False, default="")
    limitations: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    partial_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_label: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    degraded_reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
