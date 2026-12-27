from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import ForbiddenError
from app.core.request_context import request_meta
from app.core.tenancy import DEFAULT_ORGANIZATION_ID
from app.models.security import Organization
from app.schemas.security import (
    AccessReviewResponse,
    AdminSessionRead,
    AuditEventRead,
    AuditVerifyResponse,
    OrganizationRead,
    OrganizationUpdate,
    OrgMemberRead,
    OrgMemberRoleUpdate,
    PermissionInfo,
    RoleInfo,
    SecurityEventRead,
    SecurityEventUpdate,
    SecurityOverview,
    TeamCreate,
    TeamMemberRequest,
    TeamRead,
    TeamUpdate,
    UserAdminRead,
    UserCreate,
    UserCreatedResponse,
    UserPasswordResetResponse,
    UserUpdate,
)
from app.security.permissions import Permission, describe_matrix
from app.services.security_admin_service import SecurityAdminService

router = APIRouter(prefix="/security", tags=["security"])


def _service(db: DbSession, user: CurrentUser) -> SecurityAdminService:
    return SecurityAdminService(db, user)


@router.get("/overview", response_model=SecurityOverview, summary="Security and governance overview for the organization")
def security_overview(db: DbSession, user: CurrentUser) -> SecurityOverview:
    return _service(db, user).overview()


# ---------------------------------------------------------------------- security events
@router.get("/events", response_model=list[SecurityEventRead], summary="List detected security events")
def list_security_events(
    db: DbSession,
    user: CurrentUser,
    status: str | None = None,
    severity: str | None = None,
    event_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[SecurityEventRead]:
    return _service(db, user).list_security_events(status=status, severity=severity, event_type=event_type, limit=limit)


@router.get("/events/{event_id}", response_model=SecurityEventRead, summary="Get one security event")
def get_security_event(event_id: uuid.UUID, db: DbSession, user: CurrentUser) -> SecurityEventRead:
    return _service(db, user).get_security_event(event_id)


@router.patch("/events/{event_id}", response_model=SecurityEventRead, summary="Acknowledge, resolve or reopen a security event")
def update_security_event(event_id: uuid.UUID, payload: SecurityEventUpdate, request: Request, db: DbSession, user: CurrentUser) -> SecurityEventRead:
    return _service(db, user).update_security_event(event_id, payload.status, payload.note, request_meta(request))


# ---------------------------------------------------------------------- audit
@router.get("/audit", response_model=list[AuditEventRead], summary="Query the security audit log")
def list_audit_events(
    db: DbSession,
    user: CurrentUser,
    event_type: str | None = None,
    actor_email: str | None = None,
    outcome: str | None = None,
    severity: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AuditEventRead]:
    return _service(db, user).list_audit_events(
        event_type=event_type, actor_email=actor_email, outcome=outcome, severity=severity,
        date_from=date_from, date_to=date_to, limit=limit, offset=offset,
    )


@router.get("/audit/export", summary="Export audit events as CSV")
def export_audit_events(
    db: DbSession,
    user: CurrentUser,
    request: Request,
    event_type: str | None = None,
    actor_email: str | None = None,
    outcome: str | None = None,
    severity: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Response:
    csv_text = _service(db, user).export_audit_csv(
        event_type=event_type, actor_email=actor_email, outcome=outcome, severity=severity,
        date_from=date_from, date_to=date_to, meta=request_meta(request),
    )
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="sentinel-security-audit.csv"'},
    )


@router.get("/audit/{event_id}", response_model=AuditEventRead, summary="Get one audit event")
def get_audit_event(event_id: uuid.UUID, db: DbSession, user: CurrentUser) -> AuditEventRead:
    return _service(db, user).get_audit_event(event_id)


@router.post("/audit/verify", response_model=AuditVerifyResponse, summary="Verify the audit hash chain and signatures")
def verify_audit_chain(request: Request, db: DbSession, user: CurrentUser) -> AuditVerifyResponse:
    result = _service(db, user).verify_audit(request_meta(request))
    return AuditVerifyResponse(**result, verified_at=datetime.now().astimezone())


# ---------------------------------------------------------------------- users
@router.get("/users", response_model=list[UserAdminRead], summary="List users in the organization")
def list_users(
    db: DbSession,
    user: CurrentUser,
    q: str | None = Query(default=None, max_length=120),
    role: str | None = None,
    active: bool | None = None,
) -> list[UserAdminRead]:
    return _service(db, user).list_users(query=q, role=role, active=active)


@router.post("/users", response_model=UserCreatedResponse, status_code=201, summary="Create a user in the organization")
def create_user(payload: UserCreate, request: Request, db: DbSession, user: CurrentUser) -> UserCreatedResponse:
    created, temporary_password = _service(db, user).create_user(payload, request_meta(request))
    return UserCreatedResponse(user=created, temporary_password=temporary_password)


@router.get("/users/{user_id}", response_model=UserAdminRead, summary="Get one user")
def get_user(user_id: uuid.UUID, db: DbSession, user: CurrentUser) -> UserAdminRead:
    return _service(db, user).get_user(user_id)


@router.patch("/users/{user_id}", response_model=UserAdminRead, summary="Update a user's profile, role, status or MFA reset")
def update_user(user_id: uuid.UUID, payload: UserUpdate, request: Request, db: DbSession, user: CurrentUser) -> UserAdminRead:
    return _service(db, user).update_user(user_id, payload, request_meta(request))


@router.post("/users/{user_id}/reset-password", response_model=UserPasswordResetResponse, summary="Issue a single-use password reset token for a user")
def reset_user_password(user_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> UserPasswordResetResponse:
    token = _service(db, user).issue_reset_password(user_id, request_meta(request))
    from app.core.config import get_settings

    return UserPasswordResetResponse(
        reset_token=token,
        expires_in_minutes=get_settings().password_reset_expire_minutes,
        message="Share this single-use token with the user over a trusted channel. It is shown only once.",
    )


@router.post("/users/{user_id}/unlock", response_model=UserAdminRead, summary="Unlock a locked user account")
def unlock_user(user_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> UserAdminRead:
    return _service(db, user).unlock_user(user_id, request_meta(request))


@router.post("/users/{user_id}/revoke-sessions", summary="Revoke all sessions of a user")
def revoke_user_sessions(user_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> dict:
    revoked = _service(db, user).revoke_user_sessions(user_id, request_meta(request))
    return {"revoked": revoked}


# ---------------------------------------------------------------------- roles and teams
@router.get("/roles", response_model=list[RoleInfo], summary="List built-in roles and their permissions")
def list_roles(user: CurrentUser) -> list[RoleInfo]:
    return [RoleInfo(**row) for row in describe_matrix()]


@router.get("/permissions", response_model=list[PermissionInfo], summary="List all permissions")
def list_permissions(user: CurrentUser) -> list[PermissionInfo]:
    return [PermissionInfo(permission=p.value) for p in Permission]


@router.get("/teams", response_model=list[TeamRead], summary="List teams")
def list_teams(db: DbSession, user: CurrentUser) -> list[TeamRead]:
    return _service(db, user).list_teams()


@router.post("/teams", response_model=TeamRead, status_code=201, summary="Create a team")
def create_team(payload: TeamCreate, request: Request, db: DbSession, user: CurrentUser) -> TeamRead:
    return _service(db, user).create_team(payload.name, payload.description, request_meta(request))


@router.patch("/teams/{team_id}", response_model=TeamRead, summary="Update a team")
def update_team(team_id: uuid.UUID, payload: TeamUpdate, request: Request, db: DbSession, user: CurrentUser) -> TeamRead:
    return _service(db, user).update_team(team_id, name=payload.name, description=payload.description, meta=request_meta(request))


@router.delete("/teams/{team_id}", status_code=204, summary="Delete a team")
def delete_team(team_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> None:
    _service(db, user).delete_team(team_id, request_meta(request))


@router.post("/teams/{team_id}/members", response_model=TeamRead, summary="Add a member to a team")
def add_team_member(team_id: uuid.UUID, payload: TeamMemberRequest, request: Request, db: DbSession, user: CurrentUser) -> TeamRead:
    return _service(db, user).add_team_member(team_id, payload.user_id, request_meta(request))


@router.delete("/teams/{team_id}/members/{user_id}", status_code=204, summary="Remove a member from a team")
def remove_team_member(team_id: uuid.UUID, user_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> None:
    _service(db, user).remove_team_member(team_id, user_id, request_meta(request))


# ---------------------------------------------------------------------- sessions
@router.get("/sessions", response_model=list[AdminSessionRead], summary="List sessions in the organization")
def list_sessions(
    db: DbSession,
    user: CurrentUser,
    user_id: uuid.UUID | None = None,
    active_only: bool = False,
    limit: int = Query(default=200, ge=1, le=500),
) -> list[AdminSessionRead]:
    return _service(db, user).list_sessions(user_id=user_id, active_only=active_only, limit=limit)


@router.delete("/sessions/{session_id}", status_code=204, summary="Revoke a session")
def revoke_session(session_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser) -> None:
    _service(db, user).revoke_session(session_id, request_meta(request))


# ---------------------------------------------------------------------- organization and access review
@router.get("/organization", response_model=OrganizationRead, summary="Get the current organization")
def get_organization(db: DbSession, user: CurrentUser) -> OrganizationRead:
    return _service(db, user).get_organization()


@router.patch("/organization", response_model=OrganizationRead, summary="Update the current organization")
def update_organization(payload: OrganizationUpdate, request: Request, db: DbSession, user: CurrentUser) -> OrganizationRead:
    return _service(db, user).update_organization(name=payload.name, settings=payload.settings, meta=request_meta(request))


@router.get("/organization/members", response_model=list[OrgMemberRead], summary="List organization members with their roles")
def list_org_members(db: DbSession, user: CurrentUser) -> list[OrgMemberRead]:
    return _service(db, user).list_members()


@router.put("/organization/members/{user_id}/role", response_model=OrgMemberRead, summary="Change a member's role in the organization")
def set_org_member_role(user_id: uuid.UUID, payload: OrgMemberRoleUpdate, request: Request, db: DbSession, user: CurrentUser) -> OrgMemberRead:
    if not user.is_active:
        raise ForbiddenError("Inactive user")
    return _service(db, user).set_member_role(user_id, payload.role, request_meta(request))


@router.get("/access-review", response_model=AccessReviewResponse, summary="Generate a user access review report")
def access_review(db: DbSession, user: CurrentUser) -> AccessReviewResponse:
    return _service(db, user).access_review()
