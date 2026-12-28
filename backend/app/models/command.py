"""Milestone 15: Incident Command Center and operational collaboration models."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    ActionItemPriority,
    ActionItemStatus,
    CommandAssignmentStatus,
    CommandRole,
    CommentAuthorType,
    CommunicationCategory,
    CommunicationChannel,
    CommunicationDeliveryStatus,
    CommunicationStatus,
    DecisionStatus,
    EscalationLevelStatus,
    EscalationMatchMode,
    EscalationStatus,
    EscalationTrigger,
    HandoverStatus,
    PostmortemStatus,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
    str_enum,
)


class IncidentCommandAssignment(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Append-only record of a command role held by a user on one incident."""

    __tablename__ = "incident_command_assignments"
    __table_args__ = (
        Index(
            "uq_incident_command_active_commander",
            "incident_id",
            unique=True,
            postgresql_where=text("role = 'incident_commander' AND status = 'active'"),
        ),
        Index(
            "ix_incident_command_assignments_incident_status",
            "incident_id",
            "status",
        ),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    role: Mapped[CommandRole] = mapped_column(str_enum(CommandRole), nullable=False)
    status: Mapped[CommandAssignmentStatus] = mapped_column(
        str_enum(CommandAssignmentStatus),
        default=CommandAssignmentStatus.active,
        nullable=False,
    )
    scope: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    ended_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    ended_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class IncidentTimelineEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Append-only shared incident timeline entry."""

    __tablename__ = "incident_timeline_events"
    __table_args__ = (
        UniqueConstraint("incident_id", "idempotency_key", name="uq_incident_timeline_idempotency"),
        UniqueConstraint("incident_id", "source_ref", name="uq_incident_timeline_source_ref"),
        Index("ix_incident_timeline_incident_created", "incident_id", "created_at", "seq"),
        Index("ix_incident_timeline_incident_type", "incident_id", "event_type"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False)
    event_type: Mapped[TimelineEventType] = mapped_column(
        str_enum(TimelineEventType), nullable=False
    )
    visibility: Mapped[TimelineVisibility] = mapped_column(
        str_enum(TimelineVisibility),
        default=TimelineVisibility.responders,
        nullable=False,
    )
    source: Mapped[TimelineSource] = mapped_column(
        str_enum(TimelineSource), default=TimelineSource.human, nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_name: Mapped[str] = mapped_column(String(255), default="SENTINEL system", nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    entry_metadata: Mapped[dict] = mapped_column(
        "metadata", JSONB, default=dict, server_default="{}", nullable=False
    )
    references: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    pinned_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    pinned_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class IncidentComment(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Threaded responder comment or internal note on an incident."""

    __tablename__ = "incident_comments"
    __table_args__ = (
        UniqueConstraint("incident_id", "idempotency_key", name="uq_incident_comments_idempotency"),
        Index("ix_incident_comments_incident_created", "incident_id", "created_at"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incident_comments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    author_type: Mapped[CommentAuthorType] = mapped_column(
        str_enum(CommentAuthorType),
        default=CommentAuthorType.human,
        nullable=False,
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal_note: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    visibility: Mapped[TimelineVisibility] = mapped_column(
        str_enum(TimelineVisibility),
        default=TimelineVisibility.responders,
        nullable=False,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class EscalationPolicy(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Structured escalation policy with ordered levels and deterministic trigger conditions."""

    __tablename__ = "escalation_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_escalation_policies_org_name"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    match_mode: Mapped[EscalationMatchMode] = mapped_column(
        str_enum(EscalationMatchMode),
        default=EscalationMatchMode.all,
        nullable=False,
    )
    conditions: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    levels: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class IncidentEscalation(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """One escalation opened on an incident for a policy and trigger."""

    __tablename__ = "incident_escalations"
    __table_args__ = (
        Index(
            "uq_incident_escalation_active_policy",
            "incident_id",
            "policy_id",
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged')"),
        ),
        UniqueConstraint("incident_id", "dedupe_key", name="uq_incident_escalations_dedupe"),
        Index("ix_incident_escalations_status_due", "status", "next_due_at"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("escalation_policies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    policy_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    status: Mapped[EscalationStatus] = mapped_column(
        str_enum(EscalationStatus), default=EscalationStatus.open, nullable=False, index=True
    )
    trigger_type: Mapped[EscalationTrigger] = mapped_column(
        str_enum(EscalationTrigger), nullable=False
    )
    trigger_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    triggered_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    current_level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    resolve_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    exhausted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    condition_snapshot: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )


class IncidentEscalationLevel(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """State of one level of an escalation, including recorded internal notification."""

    __tablename__ = "incident_escalation_levels"
    __table_args__ = (
        UniqueConstraint("escalation_id", "level", name="uq_escalation_levels_escalation_level"),
    )

    escalation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incident_escalations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    target_role: Mapped[CommandRole | None] = mapped_column(
        str_enum(CommandRole), nullable=True
    )
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    target_user_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    channel: Mapped[str] = mapped_column(String(32), default="in_app", nullable=False)
    status: Mapped[EscalationLevelStatus] = mapped_column(
        str_enum(EscalationLevelStatus),
        default=EscalationLevelStatus.pending,
        nullable=False,
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notification_status: Mapped[str] = mapped_column(
        String(32), default="not_recorded", server_default="not_recorded", nullable=False
    )
    notification_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    timed_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class CommunicationTemplate(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Reusable internal/external communication template rendered deterministically."""

    __tablename__ = "communication_templates"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_communication_templates_org_code"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    category: Mapped[CommunicationCategory] = mapped_column(
        str_enum(CommunicationCategory), nullable=False
    )
    channel: Mapped[CommunicationChannel] = mapped_column(
        str_enum(CommunicationChannel), nullable=False
    )
    subject_template: Mapped[str] = mapped_column(String(300), nullable=False)
    body_template: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class IncidentCommunication(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A communication draft with human-approval workflow; delivery is recorded, never sent externally."""

    __tablename__ = "incident_communications"
    __table_args__ = (
        UniqueConstraint("incident_id", "idempotency_key", name="uq_incident_communications_idempotency"),
        Index("ix_incident_communications_incident_status", "incident_id", "status"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_templates.id", ondelete="SET NULL"), nullable=True
    )
    category: Mapped[CommunicationCategory] = mapped_column(
        str_enum(CommunicationCategory), nullable=False
    )
    channel: Mapped[CommunicationChannel] = mapped_column(
        str_enum(CommunicationChannel), nullable=False
    )
    audience: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[CommunicationStatus] = mapped_column(
        str_enum(CommunicationStatus), default=CommunicationStatus.draft, nullable=False
    )
    generated_from_template: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    generation_context: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    edit_history: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    sent_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_status: Mapped[CommunicationDeliveryStatus] = mapped_column(
        str_enum(CommunicationDeliveryStatus),
        default=CommunicationDeliveryStatus.not_sent,
        nullable=False,
    )
    delivery_note: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)


class IncidentDecision(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Operational decision with rationale, alternatives, evidence and append-only status history."""

    __tablename__ = "incident_decisions"
    __table_args__ = (
        UniqueConstraint("incident_id", "idempotency_key", name="uq_incident_decisions_idempotency"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    alternatives: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    status: Mapped[DecisionStatus] = mapped_column(
        str_enum(DecisionStatus), default=DecisionStatus.proposed, nullable=False
    )
    proposed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    proposed_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    participants: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incident_decisions.id", ondelete="SET NULL"), nullable=True
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incident_decisions.id", ondelete="SET NULL"), nullable=True
    )
    history: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)


class IncidentHandover(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Structured shift/incident handover that requires explicit acceptance by the receiving user."""

    __tablename__ = "incident_handovers"
    __table_args__ = (
        Index(
            "uq_incident_pending_handover",
            "incident_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        UniqueConstraint("incident_id", "idempotency_key", name="uq_incident_handovers_idempotency"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    from_user_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_user_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[HandoverStatus] = mapped_column(
        str_enum(HandoverStatus), default=HandoverStatus.pending, nullable=False
    )
    shift_summary: Mapped[str] = mapped_column(Text, nullable=False)
    current_status: Mapped[str] = mapped_column(Text, default="", nullable=False)
    outstanding_items: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    pending_approvals: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    active_remediation: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    next_actions: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    risks: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    responded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)


class IncidentPostmortem(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Structured blameless post-incident review with review, approval and publication states."""

    __tablename__ = "incident_postmortems"
    __table_args__ = (UniqueConstraint("incident_id", name="uq_incident_postmortems_incident"),)

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[PostmortemStatus] = mapped_column(
        str_enum(PostmortemStatus), default=PostmortemStatus.draft, nullable=False
    )
    title: Mapped[str] = mapped_column(String(260), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    root_cause: Mapped[str] = mapped_column(Text, default="", nullable=False)
    contributing_factors: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    detection_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    timeline_highlights: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    what_went_well: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    what_to_improve: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    severity: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    blameless: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    generated_draft: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    source_snapshot: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)

    action_items: Mapped[list["PostmortemActionItem"]] = relationship(
        back_populates="postmortem", cascade="all, delete-orphan", order_by="PostmortemActionItem.created_at"
    )


class PostmortemActionItem(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Tracked follow-up action item owned by a single accountable person."""

    __tablename__ = "postmortem_action_items"

    postmortem_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incident_postmortems.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    owner_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    priority: Mapped[ActionItemPriority] = mapped_column(
        str_enum(ActionItemPriority), default=ActionItemPriority.medium, nullable=False
    )
    status: Mapped[ActionItemStatus] = mapped_column(
        str_enum(ActionItemStatus), default=ActionItemStatus.open, nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    postmortem: Mapped[IncidentPostmortem] = relationship(back_populates="action_items")


class CommandAuditEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Append-only audit record for every command-center collaboration action."""

    __tablename__ = "command_audit_events"
    __table_args__ = (
        Index("ix_command_audit_org_created", "organization_id", "created_at"),
        Index("ix_command_audit_incident_created", "incident_id", "created_at"),
    )

    seq: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    summary: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    details: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


# Append-only guards. Timeline content and audit rows can never be rewritten or removed; the
# only permitted timeline mutation is pin/unpin metadata held by a commander or deputy.
_TIMELINE_IMMUTABLE_FIELDS = (
    "incident_id",
    "organization_id",
    "event_type",
    "visibility",
    "source",
    "actor_id",
    "actor_name",
    "title",
    "body",
    "entry_metadata",
    "references",
    "source_ref",
    "created_at",
)


@event.listens_for(IncidentTimelineEvent, "before_update")
def _timeline_before_update(_mapper, _connection, target: IncidentTimelineEvent) -> None:
    from sqlalchemy import inspect as sa_inspect

    state = sa_inspect(target)
    changed = set(state.attrs.keys())
    for history in state.attrs.values():
        if history.history.has_changes():
            changed.add(history.key)
    for field in _TIMELINE_IMMUTABLE_FIELDS:
        if field in state.attrs and state.attrs[field].history.has_changes():
            raise ValueError("Timeline entries are append-only and cannot be modified")
    _ = changed


@event.listens_for(IncidentTimelineEvent, "before_delete")
def _timeline_before_delete(_mapper, _connection, _target) -> None:
    raise ValueError("Timeline entries are append-only and cannot be deleted")


@event.listens_for(CommandAuditEvent, "before_update")
def _audit_before_update(_mapper, _connection, _target) -> None:
    raise ValueError("Command audit events are append-only")


@event.listens_for(CommandAuditEvent, "before_delete")
def _audit_before_delete(_mapper, _connection, _target) -> None:
    raise ValueError("Command audit events are append-only")
