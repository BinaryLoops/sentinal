"""Bridge-owned PostgreSQL schema. No table references a SENTINEL table."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, uuid7

ROLES = ("m16_agent", "m17_agent", "coordinator", "admin", "approver")
CREDENTIAL_TYPES = ("agent_bearer", "admin_bearer", "approver_bearer", "oauth_access")
CHANNELS = ("m16", "m17")
TASK_STATUSES = ("pending", "assigned", "in_progress", "review", "completed")
APPROVAL_STATUSES = ("pending", "approved", "denied", "expired", "consumed")
APPROVAL_ACTION_TYPES = ("git_commit", "git_merge", "deploy")
BLOCKER_NEEDS = ("clarification", "access", "dependency", "environment", "other")
REVIEW_STATUSES = ("requested", "approved", "changes_requested")
BLOCKER_STATUSES = ("open", "resolved")
SURFACES = ("mcp", "admin", "oauth", "system")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid7)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (CheckConstraint(_in_list("channel_key", CHANNELS), name="channel_key"),)

    channel_key: Mapped[str] = mapped_column(String(8), primary_key=True)
    agent_key: Mapped[str] = mapped_column(
        String(8),
        ForeignKey("agents.agent_key", use_alter=True, name="fk_channels_agent_key", deferrable=True, initially="DEFERRED"),
        nullable=False,
        unique=True,
    )
    created_at: Mapped[datetime] = _created_at()


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (CheckConstraint(_in_list("agent_key", CHANNELS), name="agent_key"),)

    agent_key: Mapped[str] = mapped_column(String(8), primary_key=True)
    channel_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("channels.channel_key", name="fk_agents_channel_key"), nullable=False, unique=True
    )
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Principal(Base):
    __tablename__ = "principals"
    __table_args__ = (CheckConstraint(_in_list("role", ROLES), name="role"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    principal_key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Credential(Base):
    __tablename__ = "credentials"
    __table_args__ = (
        CheckConstraint(_in_list("credential_type", CREDENTIAL_TYPES), name="credential_type"),
        CheckConstraint("key_id ~ '^[a-z0-9]{12}$'", name="key_id_format"),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="token_hash_format"),
        CheckConstraint(
            "(credential_type = 'oauth_access') = (family_id IS NOT NULL)",
            name="family_only_for_oauth",
        ),
        CheckConstraint(
            "(credential_type = 'oauth_access') = (issuer IS NOT NULL AND audience IS NOT NULL AND scopes IS NOT NULL)",
            name="oauth_fields_for_oauth",
        ),
        CheckConstraint("rotated_from IS NULL OR rotated_from <> id", name="rotation_not_self"),
        Index("ix_credentials_principal_type", "principal_id", "credential_type"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    key_id: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_credentials_principal_id_principals"), nullable=False
    )
    credential_type: Mapped[str] = mapped_column(String(32), nullable=False)
    family_id: Mapped[uuid.UUID | None] = mapped_column()
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(255))
    audience: Mapped[str | None] = mapped_column(String(500))
    scopes: Mapped[list[str] | None] = mapped_column(JSONB)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_from: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("credentials.id", name="fk_credentials_rotated_from_credentials", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_credentials_created_by_principals")
    )
    created_at: Mapped[datetime] = _created_at()


class OAuthClient(Base):
    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    client_secret_hash: Mapped[str | None] = mapped_column(String(255))
    redirect_uris: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    grant_types: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class OAuthAuthorizationCode(Base):
    __tablename__ = "oauth_authorization_codes"
    __table_args__ = (CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name="code_hash_format"),)

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        String(200), ForeignKey("oauth_clients.client_id", name="fk_oauth_authorization_codes_client_id"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_oauth_authorization_codes_principal_id_principals"), nullable=False
    )
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(200), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    family_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class OAuthRefreshToken(Base):
    __tablename__ = "oauth_refresh_tokens"
    __table_args__ = (
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="token_hash_format"),
        Index("ix_oauth_refresh_tokens_family_id", "family_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_oauth_refresh_tokens_principal_id_principals"), nullable=False
    )
    client_id: Mapped[str] = mapped_column(
        String(200), ForeignKey("oauth_clients.client_id", name="fk_oauth_refresh_tokens_client_id"), nullable=False
    )
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("oauth_refresh_tokens.id", name="fk_oauth_refresh_tokens_replaced_by_oauth_refresh_tokens", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()


class OAuthConsentCode(Base):
    __tablename__ = "oauth_consent_codes"
    __table_args__ = (CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name="code_hash_format"),)

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_oauth_consent_codes_principal_id_principals"), nullable=False
    )
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(_in_list("status", TASK_STATUSES), name="status"),
        CheckConstraint("priority BETWEEN 0 AND 100", name="priority_range"),
        CheckConstraint(
            "(status = 'pending' AND assigned_agent_key IS NULL) OR "
            "(status <> 'pending' AND assigned_agent_key IS NOT NULL)",
            name="assignee_matches_status",
        ),
        CheckConstraint(
            "assigned_agent_key IS NULL OR assigned_agent_key = channel_key",
            name="assignee_matches_channel",
        ),
        Index(
            "uq_tasks_active_per_agent",
            "assigned_agent_key",
            unique=True,
            postgresql_where=text("status IN ('in_progress', 'review')"),
        ),
        Index("ix_tasks_channel_status", "channel_key", "status", "priority", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    channel_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("channels.channel_key", name="fk_tasks_channel_key_channels"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    acceptance_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    assigned_agent_key: Mapped[str | None] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_tasks_assigned_agent_key_agents")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_by_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_tasks_created_by_principal_id_principals"), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaskEvent(Base):
    __tablename__ = "task_events"
    __table_args__ = (Index("ix_task_events_task_id_created_at", "task_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_task_events_task_id_tasks"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str | None] = mapped_column(String(16))
    actor_principal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_task_events_actor_principal_id_principals")
    )
    actor_role: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _created_at()


class ProgressReport(Base):
    __tablename__ = "progress_reports"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence", name="uq_progress_reports_task_id_sequence"),
        CheckConstraint("percent IS NULL OR percent BETWEEN 0 AND 100", name="percent_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_progress_reports_task_id_tasks"), nullable=False
    )
    agent_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_progress_reports_agent_key_agents"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str] = mapped_column(String(2000), nullable=False)
    percent: Mapped[int | None] = mapped_column(SmallInteger)
    branch: Mapped[str | None] = mapped_column(String(200))
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    files_touched: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    tests_run: Mapped[str | None] = mapped_column(String(500))
    next_step: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = _created_at()


class TestResult(Base):
    __tablename__ = "test_results"
    __table_args__ = (
        CheckConstraint(_in_list("result", ("passed", "failed", "error")), name="result"),
        CheckConstraint("exit_code IS NULL OR exit_code BETWEEN 0 AND 255", name="exit_code_range"),
        CheckConstraint("tests_total >= 1", name="tests_total_positive"),
        CheckConstraint(
            "tests_passed >= 0 AND tests_failed >= 0 AND tests_skipped >= 0 AND tests_errors >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint(
            "tests_passed + tests_failed + tests_skipped + tests_errors <= tests_total",
            name="counts_within_total",
        ),
        Index("ix_test_results_task_id_created_at", "task_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_test_results_task_id_tasks"), nullable=False
    )
    agent_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_test_results_agent_key_agents"), nullable=False
    )
    command: Mapped[str] = mapped_column(String(500), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(SmallInteger)
    tests_total: Mapped[int] = mapped_column(Integer, nullable=False)
    tests_passed: Mapped[int] = mapped_column(Integer, nullable=False)
    tests_failed: Mapped[int] = mapped_column(Integer, nullable=False)
    tests_skipped: Mapped[int] = mapped_column(Integer, nullable=False)
    tests_errors: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(10, 3))
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    log_excerpt: Mapped[str | None] = mapped_column(String(4000))
    artifact_refs: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = _created_at()


class Blocker(Base):
    __tablename__ = "blockers"
    __table_args__ = (
        CheckConstraint(_in_list("severity", ("low", "medium", "high", "critical")), name="severity"),
        CheckConstraint(_in_list("needs", BLOCKER_NEEDS), name="needs"),
        CheckConstraint(_in_list("status", BLOCKER_STATUSES), name="status"),
        Index("ix_blockers_task_id_status", "task_id", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_blockers_task_id_tasks"), nullable=False
    )
    agent_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_blockers_agent_key_agents"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    needs: Mapped[str] = mapped_column(String(32), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    details: Mapped[str | None] = mapped_column(String(4000))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'open'"))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_blockers_resolved_by_principals")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint(_in_list("status", REVIEW_STATUSES), name="status"),
        Index(
            "uq_reviews_open_per_task",
            "task_id",
            unique=True,
            postgresql_where=text("status = 'requested'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_reviews_task_id_tasks"), nullable=False
    )
    requested_by_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_reviews_requested_by_principal_id_principals"), nullable=False
    )
    submitted_by_agent_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_reviews_submitted_by_agent_key_agents"), nullable=False
    )
    summary: Mapped[str] = mapped_column(String(2000), nullable=False)
    repository: Mapped[str] = mapped_column(String(201), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(200))
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    files: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'requested'"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_reviews_decided_by_principals")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = _created_at()


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(_in_list("action_type", APPROVAL_ACTION_TYPES), name="action_type"),
        CheckConstraint(_in_list("status", APPROVAL_STATUSES), name="status"),
        CheckConstraint(
            "consumption_outcome IS NULL OR consumption_outcome IN ('executed', 'failed')",
            name="consumption_outcome",
        ),
        CheckConstraint(
            "decided_by IS NULL OR decided_by <> requested_by_principal_id",
            name="approver_is_not_requester",
        ),
        CheckConstraint("target_fingerprint ~ '^[0-9a-f]{64}$'", name="target_fingerprint_format"),
        Index(
            "ix_approvals_status_expires_at",
            "status",
            "expires_at",
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
        Index("ix_approvals_task_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", name="fk_approvals_task_id_tasks"), nullable=False
    )
    requested_by_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_approvals_requested_by_principal_id_principals"), nullable=False
    )
    agent_key: Mapped[str] = mapped_column(
        String(8), ForeignKey("agents.agent_key", name="fk_approvals_agent_key_agents"), nullable=False
    )
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)
    repository: Mapped[str] = mapped_column(String(201), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(200))
    target_branch: Mapped[str | None] = mapped_column(String(200))
    environment: Mapped[str | None] = mapped_column(String(40))
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    justification: Mapped[str] = mapped_column(String(4000), nullable=False)
    plan_summary: Mapped[str] = mapped_column(String(4000), nullable=False)
    target_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    review_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reviews.id", name="fk_approvals_review_id_reviews")
    )
    prior_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", name="fk_approvals_prior_approval_id_approvals")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_approvals_decided_by_principals")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(2000))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_approvals_consumed_by_principals")
    )
    consumption_outcome: Mapped[str | None] = mapped_column(String(16))
    consumption_evidence: Mapped[str | None] = mapped_column(String(4000))
    consumed_result_commit_sha: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _created_at()


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_format"),
        Index("ix_idempotency_records_expires_at", "expires_at"),
    )

    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", name="fk_idempotency_records_principal_id_principals"), primary_key=True
    )
    tool_name: Mapped[str] = mapped_column(String(100), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(_in_list("surface", SURFACES), name="surface"),
        CheckConstraint("prev_hash ~ '^[0-9a-f]{64}$'", name="prev_hash_format"),
        CheckConstraint("entry_hash ~ '^[0-9a-f]{64}$'", name="entry_hash_format"),
        Index("ix_audit_log_occurred_at", "occurred_at"),
        Index("ix_audit_log_principal_id", "principal_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    occurred_at: Mapped[datetime] = _created_at()
    request_id: Mapped[str | None] = mapped_column(String(64))
    principal_id: Mapped[uuid.UUID | None] = mapped_column()
    principal_role: Mapped[str | None] = mapped_column(String(32))
    surface: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    channel_key: Mapped[str | None] = mapped_column(String(8))
    task_id: Mapped[uuid.UUID | None] = mapped_column()
    resource_type: Mapped[str | None] = mapped_column(String(50))
    resource_id: Mapped[str | None] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    key_version: Mapped[str] = mapped_column(String(32), nullable=False)


__all__ = [
    "Agent",
    "Approval",
    "AuditLog",
    "Blocker",
    "Channel",
    "Credential",
    "IdempotencyRecord",
    "OAuthAuthorizationCode",
    "OAuthClient",
    "OAuthConsentCode",
    "OAuthRefreshToken",
    "Principal",
    "ProgressReport",
    "Review",
    "Task",
    "TaskEvent",
    "TestResult",
]
