"""Milestone 16 P1: reliability foundation (constants, permissions, models, migration)."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.base import Base
from app.models.command import CommunicationTemplate
from app.models.enums import (
    BackupRunStatus,
    CommunicationCategory,
    CommunicationChannel,
    BackupRunTrigger,
    BackupTargetType,
    BackupType,
    BackupVerificationMethod,
    BackupVerificationType,
    BackupVerificationVerdict,
    DRPlanStatus,
    DrillType,
    ExperimentStatus,
    InsightType,
    RecoveryExecutionMode,
    RecoveryExecutionStatus,
    RecoveryPattern,
    RecoveryPlanStatus,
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
    ResilienceControlType,
    ResilienceExperimentType,
    ResilienceGrade,
    RestoreValidationStatus,
    ServiceTier,
)
from app.models.reliability import (
    BackupPolicy,
    BackupRun,
    BackupVerification,
    DRPlan,
    DRPlanService,
    DRPlanVersion,
    RecoveryDrill,
    RecoveryExecution,
    RecoveryPlan,
    RecoveryStep,
    RecoveryStepExecution,
    ReliabilityAnalysis,
    ReliabilityFinding,
    ReliabilityInsight,
    ResilienceExperiment,
    ResilienceExperimentEvent,
    ResilienceScoreSnapshot,
    RestoreValidation,
    ServiceReliabilityProfile,
    ServiceReliabilityProfileVersion,
    ServiceResilienceControl,
)
from app.models.service import Service
from app.reliability import constants as C
from app.security.permissions import Permission, permissions_for_role
from tests.conftest import API, TEST_DATABASE_URL, create_service

M16_TABLES = [
    "service_reliability_profiles",
    "service_reliability_profile_versions",
    "reliability_analyses",
    "reliability_findings",
    "resilience_score_snapshots",
    "dr_plans",
    "dr_plan_services",
    "dr_plan_versions",
    "recovery_drills",
    "backup_policies",
    "backup_runs",
    "backup_verifications",
    "restore_validations",
    "recovery_plans",
    "recovery_steps",
    "recovery_executions",
    "recovery_step_executions",
    "service_resilience_controls",
    "resilience_experiments",
    "resilience_experiment_events",
    "reliability_insights",
]

M16_MODELS = [
    ServiceReliabilityProfile,
    ServiceReliabilityProfileVersion,
    ReliabilityAnalysis,
    ReliabilityFinding,
    ResilienceScoreSnapshot,
    DRPlan,
    DRPlanService,
    DRPlanVersion,
    RecoveryDrill,
    BackupPolicy,
    BackupRun,
    BackupVerification,
    RestoreValidation,
    RecoveryPlan,
    RecoveryStep,
    RecoveryExecution,
    RecoveryStepExecution,
    ServiceResilienceControl,
    ResilienceExperiment,
    ResilienceExperimentEvent,
    ReliabilityInsight,
]

PREVIOUS_REVISION = "9d1e4c7a2b10"
M16_REVISION = "a7d3e91c5b42"
P3_REVISION = "b8e4f2a6c1d3"
BACKEND_DIR = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ constants


def test_constants_weights_and_versions():
    assert sum(C.SCORE_WEIGHTS.values()) == 100
    assert C.SCORE_WEIGHTS == {
        "availability": 20,
        "redundancy": 20,
        "backup_coverage": 20,
        "recovery_readiness": 15,
        "dependency_resilience": 10,
        "runtime_resilience_controls": 10,
        "observability": 5,
    }
    assert C.SCORE_METHOD_VERSION == "resilience-v1"
    assert C.ANALYSIS_ENGINE_VERSION == "analysis-v1"
    assert C.LOW_CONFIDENCE_MISSING_WEIGHT == 30
    assert [g for g, _ in C.SCORE_GRADE_BANDS] == ["A", "B", "C", "D"]
    assert C.SCORE_GRADE_FALLBACK == "F"
    assert C.MAX_GRAPH_NODES == 2000
    assert C.MAX_GRAPH_EDGES == 10000
    assert C.MAX_EVIDENCE_BYTES == 64 * 1024
    assert C.RETENTION_ANALYSIS_DAYS == 180
    assert C.RETENTION_SCORE_SNAPSHOT_DAYS == 180
    assert C.RETENTION_CLOSED_FINDING_DAYS == 730
    assert C.RETENTION_BACKUP_RUN_DAYS == 730
    assert C.RETENTION_INSIGHT_DAYS == 365


# ---------------------------------------------------------------- permissions


def _perm_names(role: str) -> set[str]:
    return {p.value for p in permissions_for_role(role)}


def test_reliability_permissions_exist_with_expected_values():
    assert Permission.RELIABILITY_READ.value == "reliability:read"
    assert Permission.RELIABILITY_OPERATE.value == "reliability:operate"
    assert Permission.RELIABILITY_MANAGE.value == "reliability:manage"
    assert Permission.RELIABILITY_ANALYZE.value == "reliability:analyze"
    assert Permission.RELIABILITY_APPROVE.value == "reliability:approve"


def test_reliability_permission_role_matrix():
    all_five = {
        "reliability:read",
        "reliability:operate",
        "reliability:manage",
        "reliability:analyze",
        "reliability:approve",
    }
    viewer = _perm_names("viewer")
    assert "reliability:read" in viewer
    assert viewer & (all_five - {"reliability:read"}) == set()

    auditor = _perm_names("security_auditor")
    assert "reliability:read" in auditor
    assert auditor & (all_five - {"reliability:read"}) == set()

    operations = _perm_names("operations_engineer")
    assert {"reliability:read", "reliability:operate", "reliability:manage", "reliability:analyze"} <= operations
    assert "reliability:approve" not in operations

    sre_lead = _perm_names("sre_lead")
    assert all_five <= sre_lead

    responder = _perm_names("incident_responder")
    assert {"reliability:read", "reliability:operate"} <= responder
    assert "reliability:manage" not in responder
    assert "reliability:analyze" not in responder
    assert "reliability:approve" not in responder

    for admin_role in ("org_admin", "platform_admin"):
        assert all_five <= _perm_names(admin_role)


# --------------------------------------------------------------------- schema


def test_all_21_tables_registered_with_tenant_scope():
    assert len(M16_MODELS) == 21
    metadata_tables = Base.metadata.tables
    for model, expected in zip(M16_MODELS, M16_TABLES):
        assert model.__tablename__ == expected
        table = metadata_tables[expected]
        assert "organization_id" in table.c
        assert "id" in table.c


def test_database_has_all_m16_tables_and_named_objects(db):
    inspector = inspect(db.get_bind())
    preparer = db.get_bind().dialect.identifier_preparer
    existing = set(inspector.get_table_names())
    for table_name in M16_TABLES:
        assert table_name in existing
        table = Base.metadata.tables[table_name]
        db_columns = {c["name"] for c in inspector.get_columns(table_name)}
        assert db_columns == set(table.c.keys()), table_name

        db_checks = {
            row[0]
            for row in db.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'"
                ),
                {"t": table_name},
            )
        }
        assert db_checks == {c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"}

        db_uniques = {
            row[0]
            for row in db.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'u'"
                ),
                {"t": table_name},
            )
        }
        assert db_uniques == {
            c.name for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"
        }

        db_fks = {
            row[0]
            for row in db.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'f'"
                ),
                {"t": table_name},
            )
        }
        assert db_fks == {preparer.format_constraint(fk.constraint) for fk in table.foreign_keys}

        db_indexes = {
            row[0]
            for row in db.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = :t"),
                {"t": table_name},
            )
        }
        assert {idx.name for idx in table.indexes} <= db_indexes


# ------------------------------------------------------------------ builders


def _profile(service_id, **kw) -> ServiceReliabilityProfile:
    values = dict(
        service_id=service_id,
        criticality=ServiceTier.critical,
        recovery_pattern=RecoveryPattern.backup_restore,
        rto_minutes=60,
        rpo_minutes=15,
    )
    values.update(kw)
    return ServiceReliabilityProfile(**values)


def _finding(**kw) -> ReliabilityFinding:
    values = dict(
        fingerprint=uuid.uuid4().hex,
        finding_type=ReliabilityFindingType.single_point_of_failure,
        category=ReliabilityFindingCategory.availability,
        severity=ReliabilityFindingSeverity.high,
        title="Single point of failure",
        target_type=ReliabilityFindingTargetType.service,
        target_ref=str(uuid.uuid4()),
        source_type=ReliabilityFindingSourceType.analysis,
    )
    values.update(kw)
    return ReliabilityFinding(**values)


def _policy(**kw) -> BackupPolicy:
    values = dict(
        name=f"policy-{uuid.uuid4().hex[:8]}",
        target_type=BackupTargetType.database,
        schedule_cron="0 2 * * *",
        retention_days=30,
        rpo_minutes=60,
        verification_max_age_minutes=1440,
    )
    values.update(kw)
    return BackupPolicy(**values)


def _run(policy_id, **kw) -> BackupRun:
    values = dict(policy_id=policy_id, backup_type=BackupType.full, status=BackupRunStatus.succeeded)
    values.update(kw)
    return BackupRun(**values)


def _dr_plan(**kw) -> DRPlan:
    values = dict(
        name=f"plan-{uuid.uuid4().hex[:8]}",
        recovery_pattern=RecoveryPattern.warm_standby,
        rto_minutes=120,
        rpo_minutes=15,
    )
    values.update(kw)
    return DRPlan(**values)


def _recovery_plan(**kw) -> RecoveryPlan:
    values = dict(name=f"rp-{uuid.uuid4().hex[:8]}")
    values.update(kw)
    return RecoveryPlan(**values)


def _step(plan_id, order=1, **kw) -> RecoveryStep:
    values = dict(
        recovery_plan_id=plan_id,
        step_order=order,
        name="Declare disaster",
        step_type=RecoveryStepType.manual_action,
    )
    values.update(kw)
    return RecoveryStep(**values)


def _execution(plan_id, **kw) -> RecoveryExecution:
    values = dict(
        recovery_plan_id=plan_id,
        plan_version=1,
        status=RecoveryExecutionStatus.in_progress,
    )
    values.update(kw)
    return RecoveryExecution(**values)


def _control(service_id, **kw) -> ServiceResilienceControl:
    values = dict(service_id=service_id, control_type=ResilienceControlType.circuit_breaker)
    values.update(kw)
    return ServiceResilienceControl(**values)


def _experiment(**kw) -> ResilienceExperiment:
    values = dict(
        name="Dependency outage simulation",
        experiment_type=ResilienceExperimentType.dependency_outage,
        fault_kind="dependency_outage",
        target_instance="checkout-db",
        blast_radius_limit={"max_nodes": 10, "max_critical_services": 1},
    )
    values.update(kw)
    return ResilienceExperiment(**values)


def _commit(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def _violation(db, obj, constraint: str):
    db.add(obj)
    with pytest.raises(IntegrityError) as excinfo:
        db.commit()
    db.rollback()
    assert constraint in str(excinfo.value)


@pytest.fixture
def service_id(client, auth):
    data = create_service(client, auth, name=f"reliability-{uuid.uuid4().hex[:6]}")
    return uuid.UUID(data["id"])


# --------------------------------------------------------------- constraints


def test_profile_constraints(db, service_id):
    profile = _commit(db, _profile(service_id, rto_minutes=1, rpo_minutes=0))
    assert profile.version == 1

    _violation(db, _profile(service_id), "uq_service_reliability_profiles_org_service")
    _violation(db, _profile(uuid.uuid4(), rto_minutes=0), "ck_service_reliability_profiles_rto_positive")
    _violation(db, _profile(uuid.uuid4(), rpo_minutes=-1), "ck_service_reliability_profiles_rpo_non_negative")
    _violation(db, _profile(uuid.uuid4()), "fk_service_reliability_profiles_service_id_services")


def test_profile_version_unique_per_profile(db, service_id):
    profile = _commit(db, _profile(service_id))
    now = datetime.now(timezone.utc)
    _commit(
        db,
        ServiceReliabilityProfileVersion(
            profile_id=profile.id, service_id=service_id, version=1, snapshot={"rto_minutes": 60}
        ),
    )
    _violation(
        db,
        ServiceReliabilityProfileVersion(
            profile_id=profile.id, service_id=service_id, version=1, snapshot={}, created_at=now
        ),
        "uq_service_reliability_profile_versions_profile_version",
    )


def test_finding_constraints(db, service_id):
    finding = _commit(db, _finding(service_id=service_id))
    assert finding.status == ReliabilityFindingStatus.open
    assert finding.occurrence_count == 1

    _violation(db, _finding(fingerprint=finding.fingerprint), "uq_reliability_findings_org_fingerprint")
    _violation(
        db,
        _finding(status=ReliabilityFindingStatus.risk_accepted, risk_accepted_until=None),
        "ck_reliability_findings_risk_acceptance_until",
    )
    _commit(
        db,
        _finding(
            status=ReliabilityFindingStatus.risk_accepted,
            risk_accepted_until=datetime.now(timezone.utc) + timedelta(days=30),
            risk_acceptance_reason="Accepted for launch",
        ),
    )


def test_analysis_idempotency_partial_unique(db):
    key = "idem-" + uuid.uuid4().hex
    _commit(db, ReliabilityAnalysis(analysis_type=ReliabilityAnalysisType.spof, idempotency_key=key))
    _violation(
        db,
        ReliabilityAnalysis(analysis_type=ReliabilityAnalysisType.spof, idempotency_key=key),
        "uq_reliability_analyses_org_idempotency",
    )
    _commit(db, ReliabilityAnalysis(analysis_type=ReliabilityAnalysisType.spof, idempotency_key=None))
    _commit(db, ReliabilityAnalysis(analysis_type=ReliabilityAnalysisType.spof, idempotency_key=None))


def test_score_snapshot_range(db, service_id):
    _commit(db, ResilienceScoreSnapshot(service_id=service_id, overall_score=0, grade=ResilienceGrade.f))
    _commit(db, ResilienceScoreSnapshot(service_id=service_id, overall_score=100, grade=ResilienceGrade.a))
    _violation(
        db,
        ResilienceScoreSnapshot(service_id=service_id, overall_score=101, grade=ResilienceGrade.a),
        "ck_resilience_score_snapshots_score_range",
    )
    _violation(
        db,
        ResilienceScoreSnapshot(service_id=service_id, overall_score=-1, grade=ResilienceGrade.f),
        "ck_resilience_score_snapshots_score_range",
    )


def test_dr_plan_constraints_and_approved_version_link(db, service_id):
    plan = _commit(db, _dr_plan())
    _violation(db, _dr_plan(name=plan.name), "uq_dr_plans_org_name")
    _violation(db, _dr_plan(rto_minutes=0), "ck_dr_plans_rto_positive")
    _violation(db, _dr_plan(rpo_minutes=-1), "ck_dr_plans_rpo_non_negative")

    version = _commit(
        db,
        DRPlanVersion(
            dr_plan_id=plan.id,
            version=1,
            snapshot={"rto_minutes": 120},
            approved_at=datetime.now(timezone.utc),
        ),
    )
    _violation(
        db,
        DRPlanVersion(
            dr_plan_id=plan.id, version=1, snapshot={}, approved_at=datetime.now(timezone.utc)
        ),
        "uq_dr_plan_versions_plan_version",
    )
    plan.approved_version_id = version.id
    db.commit()
    assert db.get(DRPlan, plan.id).approved_version_id == version.id

    _commit(db, DRPlanService(dr_plan_id=plan.id, service_id=service_id))
    _violation(
        db, DRPlanService(dr_plan_id=plan.id, service_id=service_id), "uq_dr_plan_services_plan_service"
    )


def test_backup_policy_constraints(db):
    _commit(db, _policy(retention_days=1, keep_minimum_count=0, rpo_minutes=1, verification_max_age_minutes=1))
    _violation(db, _policy(retention_days=0), "ck_backup_policies_retention_positive")
    _violation(db, _policy(keep_minimum_count=-1), "ck_backup_policies_keep_minimum_non_negative")
    _violation(db, _policy(rpo_minutes=0), "ck_backup_policies_rpo_positive")
    _violation(db, _policy(verification_max_age_minutes=0), "ck_backup_policies_verification_age_positive")
    _violation(db, _policy(grace_minutes=-1), "ck_backup_policies_grace_non_negative")

    named = _commit(db, _policy(name="daily-checkout"))
    _violation(db, _policy(name=named.name), "uq_backup_policies_org_name")


def test_backup_run_constraints_and_idempotency(db):
    policy = _commit(db, _policy())
    scheduled = datetime.now(timezone.utc) + timedelta(hours=1)
    good_checksum = "a" * 64
    started = datetime.now(timezone.utc)
    run = _commit(
        db,
        _run(
            policy.id,
            scheduled_for=scheduled,
            started_at=started,
            completed_at=started + timedelta(minutes=5),
            duration_seconds=300,
            size_bytes=1024,
            checksum_sha256=good_checksum,
            idempotency_key="run-" + uuid.uuid4().hex,
        ),
    )
    assert run.trigger == BackupRunTrigger.schedule

    _violation(db, _run(policy.id, scheduled_for=scheduled), "uq_backup_runs_policy_scheduled")
    _violation(db, _run(policy.id, checksum_sha256="xyz"), "ck_backup_runs_checksum_format")
    _violation(
        db,
        _run(policy.id, started_at=started, completed_at=started - timedelta(minutes=1)),
        "ck_backup_runs_completed_after_started",
    )
    _violation(db, _run(policy.id, duration_seconds=-1), "ck_backup_runs_duration_non_negative")
    _violation(db, _run(policy.id, size_bytes=-1), "ck_backup_runs_size_non_negative")

    key = "run-" + uuid.uuid4().hex
    _commit(db, _run(policy.id, idempotency_key=key))
    _violation(db, _run(policy.id, idempotency_key=key), "uq_backup_runs_org_idempotency")
    # NULL scheduled_for is not constrained by the partial unique index.
    _commit(db, _run(policy.id, scheduled_for=None))
    _commit(db, _run(policy.id, scheduled_for=None))


def test_backup_verification_and_restore_validation(db):
    policy = _commit(db, _policy())
    run = _commit(db, _run(policy.id))
    now = datetime.now(timezone.utc)
    verification = _commit(
        db,
        BackupVerification(
            backup_run_id=run.id,
            verification_type=BackupVerificationType.checksum,
            method=BackupVerificationMethod.manual_attestation,
            verdict=BackupVerificationVerdict.passed,
            performed_at=now,
        ),
    )
    assert verification.verdict == BackupVerificationVerdict.passed

    _violation(
        db,
        BackupVerification(
            backup_run_id=run.id,
            verification_type=BackupVerificationType.checksum,
            method=BackupVerificationMethod.manual_attestation,
            verdict=BackupVerificationVerdict.passed,
        ),
        "performed_at",
    )
    _violation(
        db,
        BackupVerification(
            backup_run_id=uuid.uuid4(),
            verification_type=BackupVerificationType.checksum,
            method=BackupVerificationMethod.manual_attestation,
            verdict=BackupVerificationVerdict.passed,
            performed_at=now,
        ),
        "fk_backup_verifications_backup_run_id_backup_runs",
    )

    validation = _commit(db, RestoreValidation(status=RestoreValidationStatus.queued))
    assert validation.status == RestoreValidationStatus.queued
    assert validation.validation_checks == []
    with pytest.raises(IntegrityError) as excinfo:
        db.execute(
            text("UPDATE restore_validations SET status = NULL WHERE id = :id"),
            {"id": validation.id},
        )
    db.rollback()
    assert 'null value in column "status" of relation "restore_validations"' in str(excinfo.value)


def test_recovery_plan_steps_and_execution_constraints(db):
    plan = _commit(db, _recovery_plan())
    _violation(db, _recovery_plan(name=plan.name), "uq_recovery_plans_org_name")
    step = _commit(db, _step(plan.id, order=1, expected_duration_minutes=0))
    _violation(db, _step(plan.id, order=1), "uq_recovery_steps_plan_order")
    _violation(db, _step(plan.id, order=0), "ck_recovery_steps_order_positive")
    _violation(db, _step(plan.id, order=2, expected_duration_minutes=-1), "ck_recovery_steps_duration_non_negative")

    user_id = uuid.uuid4()
    # A missing user is a FK violation; use no actors for the base execution.
    execution = _commit(db, _execution(plan.id, mode=RecoveryExecutionMode.guided_manual))
    assert execution.status == RecoveryExecutionStatus.in_progress
    _ = user_id

    step_exec = _commit(
        db,
        RecoveryStepExecution(
            execution_id=execution.id,
            step_id=step.id,
            step_order=1,
            step_name=step.name,
            step_type=RecoveryStepType.manual_action,
        ),
    )
    assert step_exec.status == RecoveryStepStatus.pending
    _violation(
        db,
        RecoveryStepExecution(
            execution_id=execution.id,
            step_id=step.id,
            step_order=1,
            step_name=step.name,
            step_type=RecoveryStepType.manual_action,
        ),
        "uq_recovery_step_executions_exec_step",
    )


def test_recovery_execution_self_approval_rejected(db, admin):
    plan = _commit(db, _recovery_plan())
    _violation(
        db, _execution(plan.id, started_by=admin.id, approved_by=admin.id), "ck_recovery_executions_no_self_approval"
    )
    _commit(db, _execution(plan.id, started_by=admin.id, approved_by=None))
    key = "exec-" + uuid.uuid4().hex
    _commit(db, _execution(plan.id, idempotency_key=key))
    _violation(db, _execution(plan.id, idempotency_key=key), "uq_recovery_executions_org_idempotency")


def test_resilience_control_constraints(db, service_id, admin):
    control = _commit(db, _control(service_id))
    assert control.assessment_status.value == "unknown"
    _violation(
        db,
        _control(service_id, target_ref=""),
        "uq_service_resilience_controls_org_service_type_target",
    )
    _violation(
        db,
        _control(service_id, target_ref="pool-a", recommendation_applied=True),
        "ck_service_resilience_controls_applied_actor",
    )
    _violation(
        db,
        _control(service_id, target_ref="pool-b", recommendation_applied=True, applied_by=admin.id),
        "ck_service_resilience_controls_applied_evidence",
    )
    _commit(
        db,
        _control(
            service_id,
            target_ref="pool-c",
            recommendation_applied=True,
            applied_by=admin.id,
            applied_evidence={"source": "config-export"},
        ),
    )


def test_resilience_experiment_constraints(db, admin):
    experiment = _commit(db, _experiment())
    assert experiment.status == ExperimentStatus.draft
    assert experiment.simulated is True

    _violation(db, _experiment(simulated=False), "ck_resilience_experiments_simulation_only")
    _violation(
        db,
        _experiment(requested_by=admin.id, approved_by=admin.id),
        "ck_resilience_experiments_no_self_approval",
    )
    _violation(db, _experiment(blast_radius_limit={"max_nodes": 10}), "ck_resilience_experiments_blast_radius")
    _violation(db, _experiment(blast_radius_limit={}), "ck_resilience_experiments_blast_radius")

    event = _commit(
        db,
        ResilienceExperimentEvent(
            experiment_id=experiment.id, seq=1, event_type="created", message="Experiment drafted"
        ),
    )
    assert event.data == {}
    _violation(
        db,
        ResilienceExperimentEvent(
            experiment_id=experiment.id, seq=1, event_type="created", message="Duplicate sequence"
        ),
        "uq_resilience_experiment_events_experiment_seq",
    )

    key = "exp-" + uuid.uuid4().hex
    _commit(db, _experiment(idempotency_key=key))
    _violation(db, _experiment(idempotency_key=key), "uq_resilience_experiments_org_idempotency")


def test_reliability_insight_constraints(db):
    insight = _commit(
        db,
        ReliabilityInsight(
            insight_type=InsightType.summarize_posture,
            status="queued",
            scope_type="organization",
        ),
    )
    assert insight.status.value == "queued"

    _violation(
        db,
        ReliabilityInsight(
            insight_type=InsightType.summarize_posture,
            status="completed",
            scope_type="organization",
            narrative="",
            recommendations=[],
        ),
        "ck_reliability_insights_completed_has_output",
    )
    _commit(
        db,
        ReliabilityInsight(
            insight_type=InsightType.summarize_posture,
            status="completed",
            scope_type="organization",
            narrative="Posture summary",
            ai_generated=True,
            provider="test",
        ),
    )
    key = "ins-" + uuid.uuid4().hex
    _commit(
        db,
        ReliabilityInsight(insight_type=InsightType.summarize_posture, scope_type="organization", idempotency_key=key),
    )
    _violation(
        db,
        ReliabilityInsight(insight_type=InsightType.summarize_posture, scope_type="organization", idempotency_key=key),
        "uq_reliability_insights_org_idempotency",
    )


# ------------------------------------------------------------------- cascades


def test_cascade_and_restrict_behaviour(db, client, auth, service_id):
    profile = _commit(db, _profile(service_id))
    snapshot = _commit(db, ResilienceScoreSnapshot(service_id=service_id, grade=ResilienceGrade.c, overall_score=60))
    _commit(db, ServiceReliabilityProfileVersion(profile_id=profile.id, service_id=service_id, version=1))

    plan = _commit(db, _dr_plan())
    version = _commit(
        db,
        DRPlanVersion(dr_plan_id=plan.id, version=1, approved_at=datetime.now(timezone.utc)),
    )
    plan_service = _commit(db, DRPlanService(dr_plan_id=plan.id, service_id=service_id))
    drill = _commit(
        db,
        RecoveryDrill(
            dr_plan_id=plan.id,
            dr_plan_version_id=version.id,
            service_id=service_id,
            drill_type=DrillType.tabletop,
            title="Q4 tabletop",
        ),
    )

    policy = _commit(db, _policy())
    run = _commit(db, _run(policy.id))
    _commit(
        db,
        BackupVerification(
            backup_run_id=run.id,
            verification_type=BackupVerificationType.checksum,
            method=BackupVerificationMethod.manual_attestation,
            verdict=BackupVerificationVerdict.passed,
            performed_at=datetime.now(timezone.utc),
        ),
    )
    experiment = _commit(db, _experiment())
    _commit(
        db,
        ResilienceExperimentEvent(
            experiment_id=experiment.id, seq=1, event_type="created", message="Experiment drafted"
        ),
    )

    profile_id = profile.id
    snapshot_id = snapshot.id
    plan_id = plan.id
    plan_service_id = plan_service.id
    experiment_id = experiment.id
    run_id = run.id
    policy_id = policy.id

    # Deleting the service cascades its profiles, profile versions and score snapshots.
    db.delete(db.get(Service, service_id))
    db.commit()
    db.expire_all()
    assert db.get(ServiceReliabilityProfile, profile_id) is None
    assert db.get(ResilienceScoreSnapshot, snapshot_id) is None
    remaining_versions = db.execute(
        text("SELECT count(*) FROM service_reliability_profile_versions WHERE profile_id = :id"),
        {"id": profile_id},
    ).scalar_one()
    assert remaining_versions == 0

    assert db.get(DRPlanService, plan_service_id) is None

    # Deleting the DR plan nulls the drill reference without removing the drill,
    # and cascades remaining plan-service links.
    other_service = create_service(client, auth, name=f"reliability-{uuid.uuid4().hex[:6]}")
    other_plan_service = _commit(
        db, DRPlanService(dr_plan_id=plan_id, service_id=uuid.UUID(other_service["id"]))
    )
    other_plan_service_id = other_plan_service.id
    db.delete(db.get(DRPlan, plan_id))
    db.commit()
    db.expire_all()
    db.refresh(drill)
    assert drill.dr_plan_id is None
    assert db.get(DRPlanService, other_plan_service_id) is None

    # Deleting an experiment cascades its events.
    db.delete(db.get(ResilienceExperiment, experiment_id))
    db.commit()
    remaining_events = db.execute(
        text("SELECT count(*) FROM resilience_experiment_events WHERE experiment_id = :id"),
        {"id": experiment_id},
    ).scalar_one()
    assert remaining_events == 0

    # Deleting a backup run cascades verifications, while a policy with runs cannot be deleted.
    db.delete(db.get(BackupRun, run_id))
    db.commit()
    db.expire_all()
    remaining_verifications = db.execute(
        text("SELECT count(*) FROM backup_verifications WHERE backup_run_id = :id"),
        {"id": run_id},
    ).scalar_one()
    assert remaining_verifications == 0

    second_run = _commit(db, _run(policy_id))
    db.delete(db.get(BackupPolicy, policy_id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    assert db.get(BackupPolicy, policy_id) is not None
    db.delete(db.get(BackupRun, second_run.id))
    db.commit()


def test_recovery_plan_restrict_with_execution_and_manual_template_fk(db):
    template = _commit(
        db,
        CommunicationTemplate(
            code=f"tpl-{uuid.uuid4().hex[:6]}",
            name="Recovery step update",
            category=CommunicationCategory.status_update,
            channel=CommunicationChannel.internal,
            subject_template="Recovery update",
            body_template="Recovery step completed",
        ),
    )
    plan = _commit(db, _recovery_plan())
    step = _commit(db, _step(plan.id, order=1, linked_command_template_id=template.id))
    execution = _commit(db, _execution(plan.id))
    assert step.linked_command_template_id == template.id
    plan_id = plan.id
    step_id = step.id
    execution_id = execution.id

    db.delete(db.get(RecoveryPlan, plan_id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.delete(db.get(RecoveryExecution, execution_id))
    db.commit()
    db.delete(db.get(RecoveryPlan, plan_id))
    db.commit()
    db.expire_all()
    assert db.get(RecoveryStep, step_id) is None


# ------------------------------------------------------------------ migration


def _alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def test_single_head_revises_from_previous_release():
    script = ScriptDirectory.from_config(_alembic_config())
    heads = script.get_heads()
    assert heads == [P3_REVISION]
    p3_revision = script.get_revision(P3_REVISION)
    assert p3_revision.down_revision == M16_REVISION
    revision = script.get_revision(M16_REVISION)
    assert revision.down_revision == PREVIOUS_REVISION


@pytest.fixture
def scratch_database():
    url = make_url(TEST_DATABASE_URL)
    scratch_name = f"sentinel_m16_mig_{uuid.uuid4().hex[:8]}"
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{scratch_name}"')
    scratch_url = url.set(database=scratch_name)
    previous_env = os.environ.get("DATABASE_URL")
    try:
        yield scratch_name, scratch_url
    finally:
        if previous_env is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_env
        get_settings.cache_clear()
        with maintenance.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": scratch_name},
            )
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        maintenance.dispose()


def _assert_migration_matches_metadata(engine):
    inspector = inspect(engine)
    preparer = engine.dialect.identifier_preparer
    existing = set(inspector.get_table_names())
    for table_name in M16_TABLES:
        assert table_name in existing
        table = Base.metadata.tables[table_name]
        assert {c["name"] for c in inspector.get_columns(table_name)} == set(table.c.keys())

        with engine.connect() as conn:
            db_checks = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'"
                    ),
                    {"t": table_name},
                )
            }
            db_uniques = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'u'"
                    ),
                    {"t": table_name},
                )
            }
            db_fks = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'f'"
                    ),
                    {"t": table_name},
                )
            }
            db_indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = :t"),
                    {"t": table_name},
                )
            }
        assert db_checks == {c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"}
        assert db_uniques == {
            c.name for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"
        }
        assert db_fks == {preparer.format_constraint(fk.constraint) for fk in table.foreign_keys}
        assert {idx.name for idx in table.indexes} <= db_indexes

    # Named partial unique indexes required by the contract.
    with engine.connect() as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = ANY(:tables)"),
                {"tables": M16_TABLES},
            )
        }
    required_indexes = {
        "uq_reliability_analyses_org_idempotency",
        "uq_backup_runs_org_idempotency",
        "uq_backup_runs_policy_scheduled",
        "uq_backup_verifications_org_idempotency",
        "uq_restore_validations_org_idempotency",
        "uq_recovery_executions_org_idempotency",
        "uq_resilience_experiments_org_idempotency",
        "uq_reliability_insights_org_idempotency",
    }
    assert required_indexes <= indexes

    # Named unique constraints required by the contract.
    with engine.connect() as conn:
        unique_names = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'u' "
                    "AND conrelid::regclass::text = ANY(:tables)"
                ),
                {"tables": M16_TABLES},
            )
        }
    for required_constraint in (
        "uq_service_reliability_profiles_org_service",
        "uq_service_reliability_profile_versions_profile_version",
        "uq_reliability_findings_org_fingerprint",
        "uq_dr_plans_org_name",
        "uq_dr_plan_services_plan_service",
        "uq_dr_plan_versions_plan_version",
        "uq_backup_policies_org_name",
        "uq_recovery_plans_org_name",
        "uq_recovery_steps_plan_order",
        "uq_recovery_step_executions_exec_step",
        "uq_service_resilience_controls_org_service_type_target",
        "uq_resilience_experiment_events_experiment_seq",
    ):
        assert required_constraint in unique_names


def test_migration_upgrade_downgrade_round_trip(scratch_database, monkeypatch):
    scratch_name, scratch_url = scratch_database
    monkeypatch.setenv("DATABASE_URL", scratch_url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    config = _alembic_config()
    engine = create_engine(scratch_url)

    try:
        command.upgrade(config, PREVIOUS_REVISION)
        with engine.connect() as conn:
            base_tables = {
                row[0]
                for row in conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            }
        assert not (base_tables & set(M16_TABLES))
        assert "organizations" in base_tables and "services" in base_tables

        command.upgrade(config, "head")
        _assert_migration_matches_metadata(engine)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            fk_rows = conn.execute(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conname = 'fk_dr_plans_approved_version_id_dr_plan_versions'"
                )
            ).scalar_one()
            with_rows = {
                row[0]
                for row in conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            }
        assert version == P3_REVISION
        assert fk_rows == 1
        assert with_rows == base_tables | set(M16_TABLES)

        command.downgrade(config, M16_REVISION)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            p3_columns = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'service_reliability_profiles'"
                    )
                )
            }
        assert version == M16_REVISION
        assert "idempotency_key" not in p3_columns
        assert "idempotency_fingerprint" not in p3_columns

        command.downgrade(config, PREVIOUS_REVISION)
        with engine.connect() as conn:
            after_down = {
                row[0]
                for row in conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            }
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert after_down == base_tables
        assert not (after_down & set(M16_TABLES))
        assert version == PREVIOUS_REVISION

        # The migration is re-applicable after downgrade.
        command.upgrade(config, "head")
        _assert_migration_matches_metadata(engine)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == P3_REVISION
    finally:
        engine.dispose()
