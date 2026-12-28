"""Request schemas for the Incident Command Center API (M15)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field


class RoleAssignRequest(BaseModel):
    role: str = Field(min_length=2, max_length=32)
    user_id: uuid.UUID
    scope: str = Field(default="", max_length=240)
    notes: str | None = Field(default=None, max_length=4000)
    reason: str | None = Field(default=None, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class RoleReleaseRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class CommanderTransferRequest(BaseModel):
    to_user_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=2000)
    notes: str | None = Field(default=None, max_length=4000)


class CommanderTakeoverRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class TimelineCreateRequest(BaseModel):
    event_type: str = "note"
    title: str = Field(default="", max_length=240)
    body: str = Field(default="", max_length=20000)
    visibility: str = "responders"
    references: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)


class TimelineCorrectionRequest(BaseModel):
    title: str = Field(default="", max_length=240)
    body: str = Field(min_length=1, max_length=20000)
    visibility: str = "responders"


class TimelinePinRequest(BaseModel):
    pinned: bool


class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=20000)
    parent_id: uuid.UUID | None = None
    is_internal_note: bool = False
    visibility: str = "responders"
    idempotency_key: str | None = Field(default=None, max_length=128)


class EscalationPolicyCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=100000)
    match_mode: str = "all"
    conditions: dict[str, Any] = Field(default_factory=dict)
    levels: list[dict[str, Any]] = Field(default_factory=list)


class EscalationPolicyUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=100000)
    match_mode: str | None = None
    conditions: dict[str, Any] | None = None
    levels: list[dict[str, Any]] | None = None


class EscalationTriggerRequest(BaseModel):
    policy_id: uuid.UUID
    reason: str = Field(default="", max_length=4000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class EscalationAcknowledgeRequest(BaseModel):
    note: str = Field(default="", max_length=4000)


class EscalationAdvanceRequest(BaseModel):
    reason: str = Field(default="", max_length=4000)


class EscalationResolveRequest(BaseModel):
    reason: str = Field(default="", max_length=4000)


class EscalationTickRequest(BaseModel):
    now: datetime | None = None


class CommunicationTemplateCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=600)
    category: str
    channel: str
    subject_template: str = Field(min_length=1, max_length=300)
    body_template: str = Field(min_length=1, max_length=8000)
    enabled: bool = True


class CommunicationTemplateUpdateRequest(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=64)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=600)
    category: str | None = None
    channel: str | None = None
    subject_template: str | None = Field(default=None, max_length=300)
    body_template: str | None = Field(default=None, max_length=8000)
    enabled: bool | None = None


class CommunicationCreateRequest(BaseModel):
    template_code: str | None = Field(default=None, max_length=64)
    template_id: uuid.UUID | None = None
    category: str | None = None
    channel: str | None = None
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=20000)
    audience: str = Field(default="stakeholders", max_length=160)
    idempotency_key: str | None = Field(default=None, max_length=128)


class CommunicationUpdateRequest(BaseModel):
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=20000)
    audience: str | None = Field(default=None, max_length=160)
    category: str | None = None
    channel: str | None = None


class CommunicationRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)


class CommunicationApproveRequest(BaseModel):
    note: str = Field(default="", max_length=4000)


class CommunicationSendRequest(BaseModel):
    confirm_external: bool = False
    note: str = Field(default="", max_length=600)


class DecisionCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    rationale: str = Field(min_length=1, max_length=20000)
    alternatives: list[Any] = Field(default_factory=list, max_length=50)
    participants: list[str] = Field(default_factory=list, max_length=50)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    impact: str = Field(default="", max_length=8000)
    review_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class DecisionStatusRequest(BaseModel):
    status: str
    note: str = Field(default="", max_length=4000)


class DecisionSupersedeRequest(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    rationale: str = Field(min_length=1, max_length=20000)
    alternatives: list[Any] = Field(default_factory=list, max_length=50)
    participants: list[str] = Field(default_factory=list, max_length=50)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    impact: str = Field(default="", max_length=8000)
    review_at: datetime | None = None


class HandoverCreateRequest(BaseModel):
    to_user_id: uuid.UUID
    shift_summary: str = Field(min_length=3, max_length=8000)
    current_status: str | None = Field(default=None, max_length=4000)
    outstanding_items: list[str] | None = None
    pending_approvals: list[Any] | None = None
    active_remediation: list[Any] | None = None
    next_actions: list[str] | None = None
    risks: list[str] | None = None
    notes: str | None = Field(default=None, max_length=8000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class HandoverRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)


class PostmortemCreateRequest(BaseModel):
    generate: bool = True
    title: str | None = Field(default=None, max_length=260)
    summary: str | None = Field(default=None, max_length=20000)
    impact: str | None = Field(default=None, max_length=20000)
    root_cause: str | None = Field(default=None, max_length=20000)
    contributing_factors: list[str] | None = None
    detection_notes: str | None = Field(default=None, max_length=20000)
    timeline_highlights: list[Any] | None = None
    what_went_well: list[str] | None = None
    what_to_improve: list[str] | None = None
    severity: str | None = Field(default=None, max_length=32)
    blameless: bool = True


class PostmortemUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=260)
    summary: str | None = Field(default=None, max_length=20000)
    impact: str | None = Field(default=None, max_length=20000)
    root_cause: str | None = Field(default=None, max_length=20000)
    contributing_factors: list[str] | None = None
    detection_notes: str | None = Field(default=None, max_length=20000)
    timeline_highlights: list[Any] | None = None
    what_went_well: list[str] | None = None
    what_to_improve: list[str] | None = None
    severity: str | None = Field(default=None, max_length=32)
    blameless: bool | None = None
    review_notes: str | None = Field(default=None, max_length=8000)


class PostmortemApproveRequest(BaseModel):
    review_notes: str = Field(default="", max_length=8000)


class PostmortemRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=8000)


class ActionItemCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    description: str = Field(default="", max_length=8000)
    owner_id: uuid.UUID | None = None
    owner_name: str = Field(default="", max_length=255)
    due_date: date | None = None
    priority: str = "medium"


class ActionItemUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    description: str | None = Field(default=None, max_length=8000)
    owner_id: uuid.UUID | None = None
    owner_name: str | None = Field(default=None, max_length=255)
    due_date: date | None = None
    priority: str | None = None
    status: str | None = None
