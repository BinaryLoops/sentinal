from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMModel
from app.schemas.auth import _validate_email

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")


class UserAdminRead(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    role_label: str = ""
    is_active: bool
    mfa_enabled: bool = False
    must_change_password: bool = False
    failed_login_count: int = 0
    locked_until: datetime | None = None
    last_login_at: datetime | None = None
    password_changed_at: datetime | None = None
    organization_id: uuid.UUID | None = None
    created_at: datetime


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=2, max_length=32)
    password: str | None = Field(default=None, max_length=128)
    is_active: bool = True

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class UserCreatedResponse(BaseModel):
    user: UserAdminRead
    temporary_password: str | None = None


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = Field(default=None, min_length=2, max_length=32)
    is_active: bool | None = None
    reset_mfa: bool = False
    reason: str = Field(default="", max_length=500)


class UserPasswordResetResponse(BaseModel):
    reset_token: str
    expires_in_minutes: int
    message: str


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class TeamRead(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    created_at: datetime
    member_ids: list[uuid.UUID] = []


class TeamMemberRequest(BaseModel):
    user_id: uuid.UUID


class SecurityEventRead(ORMModel):
    id: uuid.UUID
    event_type: str
    severity: str
    status: str
    title: str
    description: str
    evidence: dict = {}
    dedup_key: str
    occurrences: int
    first_seen_at: datetime
    last_seen_at: datetime
    incident_id: uuid.UUID | None = None
    acknowledged_by: uuid.UUID | None = None
    acknowledged_at: datetime | None = None
    resolved_by: uuid.UUID | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class SecurityEventUpdate(BaseModel):
    status: str = Field(pattern="^(acknowledged|resolved|open)$")
    note: str = Field(default="", max_length=1000)


class AuditEventRead(ORMModel):
    id: uuid.UUID
    seq: int
    actor_user_id: uuid.UUID | None = None
    actor_email: str
    actor_role: str
    event_type: str
    outcome: str
    severity: str
    ip_address: str
    request_id: str
    resource_type: str
    resource_id: str
    details: dict = {}
    prev_hash: str
    entry_hash: str
    signature: str
    created_at: datetime


class AuditVerifyResponse(BaseModel):
    valid: bool
    checked: int
    total: int
    first_invalid_seq: int | None = None
    failure_reason: str | None = None
    head_hash: str
    algorithm: str
    verified_at: datetime


class AdminSessionRead(ORMModel):
    id: uuid.UUID
    user_id: uuid.UUID
    user_email: str = ""
    created_at: datetime
    expires_at: datetime
    last_seen_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    ip_address: str = ""
    user_agent: str = ""


class OrganizationRead(ORMModel):
    id: uuid.UUID
    name: str
    slug: str
    is_platform: bool
    settings: dict = {}
    created_at: datetime


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    settings: dict | None = None


class RoleInfo(BaseModel):
    role: str
    label: str
    permissions: list[str]


class PermissionInfo(BaseModel):
    permission: str
    description: str = ""


class AlertmanagerWebhookTokenInfo(BaseModel):
    configured: bool


class AccessReviewUser(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    role_label: str
    is_active: bool
    mfa_enabled: bool
    last_login_at: datetime | None = None
    created_at: datetime
    flags: list[str] = []


class AccessReviewResponse(BaseModel):
    generated_at: datetime
    organization_id: uuid.UUID | None = None
    summary: dict
    users: list[AccessReviewUser]
    inactive_sessions_revoked_suggestion: int = 0


class OrgMemberRead(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool


class OrgMemberRoleUpdate(BaseModel):
    role: str = Field(min_length=2, max_length=32)
    reason: str = Field(default="", max_length=500)


class SecurityOverview(BaseModel):
    organization: dict
    users: dict
    events: dict
    audit: dict
    recent_events: list[SecurityEventRead] = []
    recent_audit: list[AuditEventRead] = []
    roles: dict
    mfa_adoption_percent: float
