"""Administration of users, teams, organizations, sessions and security review data.

Every method assumes the database session is already bound to the caller's organization by
the authentication dependency; tenant-scoped queries can therefore only see that organization.
"""

from __future__ import annotations

import csv
import io
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.core.security import hash_password
from app.core.tenancy import INCLUDE_ALL_ORGANIZATIONS, session_organization
from app.models.security import (
    Organization,
    OrganizationMembership,
    SecurityAuditEvent,
    SecurityEvent,
    Team,
    TeamMember,
    UserSession,
)
from app.models.user import User
from app.repositories.users import UserRepository
from app.services.auth_service import RequestMeta
from app.schemas.security import (
    AccessReviewResponse,
    AccessReviewUser,
    AdminSessionRead,
    AuditEventRead,
    OrganizationRead,
    OrgMemberRead,
    SecurityEventRead,
    SecurityOverview,
    TeamRead,
    UserAdminRead,
    UserCreate,
    UserUpdate,
)
from app.security.passwords import PasswordPolicyError, validate_password
from app.security.permissions import (
    Permission,
    ROLE_LABELS,
    Role,
    assignable_roles,
    describe_matrix,
    normalize_role,
    permission_names,
    role_label,
)
from app.services.auth_service import AuthService
from app.services.security_audit import EXPORT_LIMIT, SecurityAuditService
from app.services.security_monitor import SecurityMonitor

DORMANT_DAYS = 90
SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


class SecurityAdminService:
    def __init__(self, db: Session, actor: User):
        self.db = db
        self.actor = actor
        self.org_id = session_organization(db) or actor.organization_id
        self.audit = SecurityAuditService(db)
        self.monitor = SecurityMonitor(db)

    # ------------------------------------------------------------------ helpers
    def _actor_role(self) -> str:
        return getattr(self.actor, "active_role", None) or self.actor.role

    def _audit(self, event_type: str, *, resource_type: str = "", resource_id: str = "", details: dict | None = None,
               outcome: str = "success", severity: str = "info", meta: RequestMeta | None = None,
               target_email: str = "") -> None:
        meta = meta or RequestMeta()
        payload = dict(details or {})
        if target_email:
            payload["target_email"] = target_email
        self.audit.record(
            event_type=event_type,
            outcome=outcome,
            severity=severity,
            actor=self.actor,
            actor_role=self._actor_role(),
            ip_address=meta.ip_address,
            user_agent=meta.user_agent,
            request_id=meta.request_id,
            resource_type=resource_type,
            resource_id=resource_id,
            details=payload,
            organization_id=self.org_id,
        )

    def _user_or_404(self, user_id: uuid.UUID) -> User:
        user = self.db.scalars(select(User).where(User.id == user_id)).first()
        if user is not None:
            return user
        exists_elsewhere = self.db.execute(
            select(User.id).where(User.id == user_id).execution_options(**{INCLUDE_ALL_ORGANIZATIONS: True})
        ).first()
        if exists_elsewhere:
            self.audit.record_committed(
                event_type="tenant.cross_org_denied",
                outcome="denied",
                severity="warning",
                actor=self.actor,
                actor_role=self._actor_role(),
                resource_type="user",
                resource_id=str(user_id),
                details={"action": "user_lookup"},
                organization_id=self.org_id,
            )
            self.monitor.record_committed(
                "cross_tenant_access_denied",
                severity="high",
                description=f"User {self.actor.email} attempted to access a user outside their organization",
                dedup_key=f"cross-tenant:{self.actor.id}:user",
                evidence={"actor": self.actor.email, "resource": str(user_id)},
                organization_id=self.org_id,
            )
        raise NotFoundError("User not found")

    def _team_or_404(self, team_id: uuid.UUID) -> Team:
        team = self.db.scalars(select(Team).where(Team.id == team_id)).first()
        if team is None:
            raise NotFoundError("Team not found")
        return team

    def _check_assignable(self, role: str) -> Role:
        normalized = normalize_role(role)
        if normalized is None:
            raise BadRequestError("Unknown role", {"allowed": assignable_roles(self._actor_role())})
        allowed = assignable_roles(self._actor_role())
        if normalized.value not in allowed:
            raise ForbiddenError("You cannot assign that role")
        return normalized

    def _is_last_active_admin(self, target: User) -> bool:
        target_role = normalize_role(target.role)
        if target_role not in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN) or not target.is_active:
            return False
        others = self.db.execute(
            select(func.count()).select_from(User).where(
                User.id != target.id,
                User.is_active.is_(True),
                User.role.in_([r.value for r in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN)] + ["admin"]),
            )
        ).scalar_one()
        return others == 0

    def _sync_membership(self, user_id: uuid.UUID, role: str) -> None:
        membership = self.db.scalars(
            select(OrganizationMembership).where(
                OrganizationMembership.user_id == user_id,
                OrganizationMembership.organization_id == self.org_id,
            )
        ).first()
        if membership is None:
            self.db.add(OrganizationMembership(user_id=user_id, organization_id=self.org_id, role=role))
        else:
            membership.role = role

    def _read_user(self, user: User) -> UserAdminRead:
        data = UserAdminRead.model_validate(user)
        return data.model_copy(update={"role_label": role_label(user.role)})

    def _read_team(self, team: Team) -> TeamRead:
        members = self.db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == team.id)).all()
        data = TeamRead.model_validate(team)
        return data.model_copy(update={"member_ids": list(members)})

    # ------------------------------------------------------------------ users
    def list_users(self, *, query: str | None = None, role: str | None = None, active: bool | None = None) -> list[UserAdminRead]:
        stmt = select(User).order_by(User.email.asc())
        if query:
            like = f"%{query.strip().lower()}%"
            stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like)))
        if role:
            stmt = stmt.where(User.role == role)
        if active is not None:
            stmt = stmt.where(User.is_active.is_(active))
        return [self._read_user(u) for u in self.db.scalars(stmt).all()]

    def get_user(self, user_id: uuid.UUID) -> UserAdminRead:
        return self._read_user(self._user_or_404(user_id))

    def create_user(self, payload: UserCreate, meta: RequestMeta) -> tuple[UserAdminRead, str | None]:
        normalized = self._check_assignable(payload.role)
        temporary_password: str | None = None
        if payload.password:
            try:
                validate_password(payload.password, email=payload.email, full_name=payload.full_name)
            except PasswordPolicyError as exc:
                raise BadRequestError(str(exc), {"problems": exc.problems}) from exc
            password = payload.password
        else:
            temporary_password = f"Tmp-{secrets.token_urlsafe(9)}-9aZ"
            password = temporary_password
        user = User(
            email=payload.email,
            full_name=payload.full_name.strip(),
            role=normalized.value,
            hashed_password=hash_password(password),
            is_active=payload.is_active,
            must_change_password=True,
            organization_id=self.org_id,
        )
        self.db.add(user)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise BadRequestError("A user with that email already exists") from exc
        self._sync_membership(user.id, normalized.value)
        self._audit(
            "user.created",
            resource_type="user",
            resource_id=str(user.id),
            target_email=user.email,
            details={"role": normalized.value, "temporary_password_issued": temporary_password is not None},
            meta=meta,
        )
        if normalized in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN):
            self.monitor.record(
                "privilege_escalation",
                severity="medium",
                description=f"Administrative account created: {user.email}",
                dedup_key=f"admin-granted:{user.id}",
                evidence={"email": user.email, "role": normalized.value, "actor": self.actor.email},
                organization_id=self.org_id,
            )
        self.db.commit()
        return self._read_user(user), temporary_password

    def update_user(self, user_id: uuid.UUID, payload: UserUpdate, meta: RequestMeta) -> UserAdminRead:
        user = self._user_or_404(user_id)
        if user.id == self.actor.id:
            if payload.is_active is False:
                raise BadRequestError("You cannot deactivate your own account")
            if payload.role is not None and normalize_role(payload.role) != normalize_role(user.role):
                raise BadRequestError("You cannot change your own role")
        changes: dict = {}
        if payload.full_name is not None and payload.full_name.strip() != user.full_name:
            changes["full_name"] = {"from": user.full_name, "to": payload.full_name.strip()}
            user.full_name = payload.full_name.strip()
        if payload.role is not None:
            normalized = self._check_assignable(payload.role)
            if normalize_role(user.role.value if isinstance(user.role, Role) else user.role) != normalized:
                if normalize_role(user.role) in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN) and self._is_last_active_admin(user):
                    raise BadRequestError("The last active administrator cannot be demoted")
                if normalize_role(user.role) is Role.PLATFORM_ADMIN and normalize_role(self._actor_role()) is not Role.PLATFORM_ADMIN:
                    raise ForbiddenError("Only a platform administrator can modify a platform administrator")
                changes["role"] = {"from": user.role, "to": normalized.value}
                user.role = normalized.value
                self._sync_membership(user.id, normalized.value)
        if payload.is_active is not None and payload.is_active != user.is_active:
            if payload.is_active is False and self._is_last_active_admin(user):
                raise BadRequestError("The last active administrator cannot be deactivated")
            changes["is_active"] = {"from": user.is_active, "to": payload.is_active}
            user.is_active = payload.is_active
            if not payload.is_active:
                AuthService(self.db).revoke_all_sessions(user.id, reason="account_deactivated")
        if payload.reset_mfa:
            if user.mfa_enabled or user.mfa_pending_secret_encrypted:
                changes["mfa_reset"] = True
            user.mfa_enabled = False
            user.mfa_secret_encrypted = None
            user.mfa_pending_secret_encrypted = None
            user.mfa_failed_attempts = 0
        if payload.reason:
            changes["reason"] = payload.reason
        if not changes:
            return self._read_user(user)
        for key in ("full_name", "role", "is_active", "mfa_reset"):
            if key in changes:
                self._audit(
                    f"user.{'role_changed' if key == 'role' else key}",
                    resource_type="user",
                    resource_id=str(user.id),
                    target_email=user.email,
                    details={key: changes[key], **({"reason": payload.reason} if payload.reason else {})},
                    meta=meta,
                )
        if "role" in changes:
            old_role = changes["role"]["from"]
            new_role = changes["role"]["to"]
            if new_role in (Role.ORG_ADMIN.value, Role.PLATFORM_ADMIN.value) and old_role != new_role:
                self.monitor.record(
                    "privilege_escalation",
                    severity="high",
                    description=f"{user.email} was granted the {new_role} role by {self.actor.email}",
                    dedup_key=f"role-granted:{user.id}:{new_role}",
                    evidence={"before": old_role, "after": new_role, "actor": self.actor.email, "reason": payload.reason},
                    organization_id=self.org_id,
                )
        self.db.commit()
        return self._read_user(user)

    def unlock_user(self, user_id: uuid.UUID, meta: RequestMeta) -> UserAdminRead:
        user = self._user_or_404(user_id)
        user.failed_login_count = 0
        user.locked_until = None
        user.mfa_failed_attempts = 0
        self._audit("user.unlocked", resource_type="user", resource_id=str(user.id), target_email=user.email, meta=meta)
        self.db.commit()
        return self._read_user(user)

    def issue_reset_password(self, user_id: uuid.UUID, meta: RequestMeta) -> str:
        user = self._user_or_404(user_id)
        if normalize_role(user.role) is Role.PLATFORM_ADMIN and normalize_role(self._actor_role()) is not Role.PLATFORM_ADMIN:
            raise ForbiddenError("Only a platform administrator can reset another platform administrator")
        token = AuthService(self.db).issue_admin_reset_token(self.actor, user, meta)
        AuthService(self.db).revoke_all_sessions(user.id, reason="admin_password_reset")
        self.db.commit()
        return token

    # ------------------------------------------------------------------ sessions
    def list_sessions(self, *, user_id: uuid.UUID | None = None, active_only: bool = False, limit: int = 200) -> list[AdminSessionRead]:
        stmt = (
            select(UserSession, User.email)
            .join(User, User.id == UserSession.user_id)
            .order_by(UserSession.created_at.desc())
            .limit(min(limit, 500))
        )
        now = datetime.now(timezone.utc)
        if user_id is not None:
            stmt = stmt.where(UserSession.user_id == user_id)
        if active_only:
            stmt = stmt.where(UserSession.revoked_at.is_(None), UserSession.expires_at > now)
        rows = self.db.execute(stmt).all()
        result = []
        for session, email in rows:
            data = AdminSessionRead.model_validate(session)
            result.append(data.model_copy(update={"user_email": email}))
        return result

    def revoke_session(self, session_id: uuid.UUID, meta: RequestMeta) -> None:
        session = self.db.get(UserSession, session_id)
        if session is None:
            raise NotFoundError("Session not found")
        if session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            session.revoked_reason = "revoked_by_administrator"
        self._audit(
            "session.revoked_by_admin",
            resource_type="session",
            resource_id=str(session_id),
            details={"target_user_id": str(session.user_id)},
            meta=meta,
        )
        self.db.commit()

    def revoke_user_sessions(self, user_id: uuid.UUID, meta: RequestMeta) -> int:
        user = self._user_or_404(user_id)
        revoked = AuthService(self.db).revoke_all_sessions(user.id, reason="revoked_by_administrator")
        self._audit(
            "session.revoked_all_for_user",
            resource_type="user",
            resource_id=str(user.id),
            target_email=user.email,
            details={"revoked": revoked},
            meta=meta,
        )
        self.db.commit()
        return revoked

    # ------------------------------------------------------------------ teams
    def list_teams(self) -> list[TeamRead]:
        return [self._read_team(team) for team in self.db.scalars(select(Team).order_by(Team.name.asc())).all()]

    def create_team(self, name: str, description: str, meta: RequestMeta) -> TeamRead:
        team = Team(name=name.strip(), description=description.strip(), created_by=self.actor.id, organization_id=self.org_id)
        self.db.add(team)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise BadRequestError("A team with that name already exists") from exc
        self._audit("team.created", resource_type="team", resource_id=str(team.id), details={"name": team.name}, meta=meta)
        self.db.commit()
        return self._read_team(team)

    def update_team(self, team_id: uuid.UUID, *, name: str | None, description: str | None, meta: RequestMeta) -> TeamRead:
        team = self._team_or_404(team_id)
        changes: dict = {}
        if name is not None and name.strip() != team.name:
            changes["name"] = {"from": team.name, "to": name.strip()}
            team.name = name.strip()
        if description is not None and description.strip() != team.description:
            changes["description"] = {"from": team.description, "to": description.strip()}
            team.description = description.strip()
        if changes:
            try:
                self.db.flush()
            except IntegrityError as exc:
                self.db.rollback()
                raise BadRequestError("A team with that name already exists") from exc
            self._audit("team.updated", resource_type="team", resource_id=str(team.id), details=changes, meta=meta)
            self.db.commit()
        return self._read_team(team)

    def delete_team(self, team_id: uuid.UUID, meta: RequestMeta) -> None:
        team = self._team_or_404(team_id)
        name = team.name
        self.db.delete(team)
        self._audit("team.deleted", resource_type="team", resource_id=str(team_id), details={"name": name}, meta=meta)
        self.db.commit()

    def add_team_member(self, team_id: uuid.UUID, user_id: uuid.UUID, meta: RequestMeta) -> TeamRead:
        team = self._team_or_404(team_id)
        user = self._user_or_404(user_id)
        existing = self.db.scalars(
            select(TeamMember).where(TeamMember.team_id == team.id, TeamMember.user_id == user.id)
        ).first()
        if existing is None:
            self.db.add(TeamMember(team_id=team.id, user_id=user.id))
            self._audit(
                "team.member_added",
                resource_type="team",
                resource_id=str(team.id),
                target_email=user.email,
                details={"name": team.name},
                meta=meta,
            )
            self.db.commit()
        return self._read_team(team)

    def remove_team_member(self, team_id: uuid.UUID, user_id: uuid.UUID, meta: RequestMeta) -> None:
        team = self._team_or_404(team_id)
        membership = self.db.scalars(
            select(TeamMember).where(TeamMember.team_id == team.id, TeamMember.user_id == user_id)
        ).first()
        if membership is None:
            raise NotFoundError("Team member not found")
        self.db.delete(membership)
        self._audit(
            "team.member_removed",
            resource_type="team",
            resource_id=str(team.id),
            details={"name": team.name, "user_id": str(user_id)},
            meta=meta,
        )
        self.db.commit()

    # ------------------------------------------------------------------ organization
    def get_organization(self) -> OrganizationRead:
        org = self.db.get(Organization, self.org_id)
        if org is None:
            raise NotFoundError("Organization not found")
        return OrganizationRead.model_validate(org)

    def update_organization(self, *, name: str | None, settings: dict | None, meta: RequestMeta) -> OrganizationRead:
        org = self.db.get(Organization, self.org_id)
        if org is None:
            raise NotFoundError("Organization not found")
        changes: dict = {}
        if name is not None and name.strip() != org.name:
            changes["name"] = {"from": org.name, "to": name.strip()}
            org.name = name.strip()
        if settings is not None:
            if len(str(settings)) > 4096:
                raise BadRequestError("Organization settings are too large")
            changes["settings"] = {"from": org.settings, "to": settings}
            org.settings = settings
        if changes:
            self._audit("organization.updated", resource_type="organization", resource_id=str(org.id), details=changes, meta=meta)
            self.db.commit()
        return OrganizationRead.model_validate(org)

    def list_members(self) -> list[OrgMemberRead]:
        rows = self.db.execute(
            select(User, OrganizationMembership)
            .outerjoin(
                OrganizationMembership,
                (OrganizationMembership.user_id == User.id) & (OrganizationMembership.organization_id == self.org_id),
            )
            .order_by(User.email.asc())
        ).all()
        return [
            OrgMemberRead(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=(membership.role if membership else user.role),
                is_active=user.is_active,
            )
            for user, membership in rows
        ]

    def set_member_role(self, user_id: uuid.UUID, role: str, meta: RequestMeta) -> OrgMemberRead:
        user = self._user_or_404(user_id)
        normalized = self._check_assignable(role)
        previous = user.role
        if user.id == self.actor.id and normalized != normalize_role(user.role):
            raise BadRequestError("You cannot change your own role")
        if user.id == self.actor.id:
            raise BadRequestError("You cannot change your own role")
        if normalized is Role.PLATFORM_ADMIN and normalize_role(self._actor_role()) is not Role.PLATFORM_ADMIN:
            raise ForbiddenError("Only a platform administrator can grant that role")
        if self._is_last_active_admin(user) and normalized not in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN):
            raise BadRequestError("The last active administrator cannot be demoted")
        user.role = normalized.value
        self._sync_membership(user.id, normalized.value)
        self._audit(
            "user.role_changed",
            resource_type="user",
            resource_id=str(user.id),
            target_email=user.email,
            details={"role": {"from": previous, "to": normalized.value}, "reason": meta.request_id},
            meta=meta,
        )
        if normalized in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN) and normalize_role(previous) != normalized:
            self.monitor.record(
                "privilege_escalation",
                severity="high",
                description=f"{user.email} was granted the {normalized.value} role by {self.actor.email}",
                dedup_key=f"role-granted:{user.id}:{normalized.value}",
                evidence={"before": previous, "after": normalized.value, "actor": self.actor.email},
                organization_id=self.org_id,
            )
        self.db.commit()
        return OrgMemberRead(user_id=user.id, email=user.email, full_name=user.full_name, role=user.role, is_active=user.is_active)

    # ------------------------------------------------------------------ security events
    def list_security_events(self, *, status: str | None = None, severity: str | None = None, event_type: str | None = None, limit: int = 100) -> list[SecurityEventRead]:
        stmt = select(SecurityEvent).order_by(SecurityEvent.last_seen_at.desc()).limit(min(limit, 500))
        if status:
            stmt = stmt.where(SecurityEvent.status == status)
        if severity:
            stmt = stmt.where(SecurityEvent.severity == severity)
        if event_type:
            stmt = stmt.where(SecurityEvent.event_type == event_type)
        return [SecurityEventRead.model_validate(e) for e in self.db.scalars(stmt).all()]

    def get_security_event(self, event_id: uuid.UUID) -> SecurityEventRead:
        event = self.db.scalars(select(SecurityEvent).where(SecurityEvent.id == event_id)).first()
        if event is None:
            raise NotFoundError("Security event not found")
        return SecurityEventRead.model_validate(event)

    def update_security_event(self, event_id: uuid.UUID, status: str, note: str, meta: RequestMeta) -> SecurityEventRead:
        event = self.db.scalars(select(SecurityEvent).where(SecurityEvent.id == event_id)).first()
        if event is None:
            raise NotFoundError("Security event not found")
        now = datetime.now(timezone.utc)
        previous = event.status
        event.status = status
        if status == "acknowledged":
            event.acknowledged_by = self.actor.id
            event.acknowledged_at = now
        elif status == "resolved":
            event.resolved_by = self.actor.id
            event.resolved_at = now
        elif status == "open":
            event.resolved_by = None
            event.resolved_at = None
        self._audit(
            "security_event.updated",
            resource_type="security_event",
            resource_id=str(event.id),
            details={"from": previous, "to": status, "note": note},
            meta=meta,
        )
        self.db.commit()
        return SecurityEventRead.model_validate(event)

    # ------------------------------------------------------------------ audit
    def list_audit_events(
        self,
        *,
        event_type: str | None = None,
        actor_email: str | None = None,
        outcome: str | None = None,
        severity: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditEventRead]:
        stmt = self._audit_query(event_type, actor_email, outcome, severity, date_from, date_to)
        stmt = stmt.order_by(SecurityAuditEvent.seq.desc()).limit(min(limit, 500)).offset(max(offset, 0))
        return [AuditEventRead.model_validate(e) for e in self.db.scalars(stmt).all()]

    def _audit_query(self, event_type, actor_email, outcome, severity, date_from, date_to):
        stmt = select(SecurityAuditEvent).where(SecurityAuditEvent.organization_id == self.org_id)
        if event_type:
            stmt = stmt.where(SecurityAuditEvent.event_type == event_type)
        if actor_email:
            stmt = stmt.where(func.lower(SecurityAuditEvent.actor_email) == actor_email.strip().lower())
        if outcome:
            stmt = stmt.where(SecurityAuditEvent.outcome == outcome)
        if severity:
            stmt = stmt.where(SecurityAuditEvent.severity == severity)
        if date_from is not None:
            stmt = stmt.where(SecurityAuditEvent.created_at >= date_from)
        if date_to is not None:
            stmt = stmt.where(SecurityAuditEvent.created_at <= date_to)
        return stmt

    def get_audit_event(self, event_id: uuid.UUID) -> AuditEventRead:
        stmt = select(SecurityAuditEvent).where(
            SecurityAuditEvent.id == event_id, SecurityAuditEvent.organization_id == self.org_id
        )
        event = self.db.scalars(stmt).first()
        if event is None:
            raise NotFoundError("Audit event not found")
        return AuditEventRead.model_validate(event)

    def verify_audit(self, meta: RequestMeta) -> dict:
        result = self.audit.verify_chain(self.org_id)
        self._audit(
            "audit.chain_verified",
            outcome="success" if result["valid"] else "failure",
            severity="info" if result["valid"] else "critical",
            details={k: result[k] for k in ("valid", "checked", "total", "first_invalid_seq", "failure_reason", "head_hash")},
            meta=meta,
        )
        if not result["valid"]:
            self.monitor.record(
                "audit_chain_broken",
                severity="critical",
                title="Security audit chain integrity failure",
                description=f"Audit chain verification failed at sequence {result['first_invalid_seq']} ({result['failure_reason']})",
                dedup_key=f"audit-chain-broken:{self.org_id}",
                evidence=result,
                organization_id=self.org_id,
            )
        self.db.commit()
        return result

    def export_audit_csv(
        self, *, event_type=None, actor_email=None, outcome=None, severity=None, date_from=None, date_to=None, meta: RequestMeta
    ) -> str:
        stmt = self._audit_query(event_type, actor_email, outcome, severity, date_from, date_to)
        stmt = stmt.order_by(SecurityAuditEvent.seq.asc()).limit(EXPORT_LIMIT)
        rows = self.db.scalars(stmt).all()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["seq", "created_at", "event_type", "outcome", "severity", "actor_email", "actor_role", "ip_address",
             "resource_type", "resource_id", "request_id", "entry_hash", "signature"]
        )
        for e in rows:
            writer.writerow(
                [e.seq, e.created_at.isoformat() if e.created_at else "", e.event_type, e.outcome, e.severity,
                 e.actor_email, e.actor_role, e.ip_address, e.resource_type, e.resource_id, e.request_id,
                 e.entry_hash, e.signature]
            )
        self._audit("audit.exported", details={"rows": len(rows)}, meta=meta)
        self.db.commit()
        return buffer.getvalue()

    # ------------------------------------------------------------------ overview and access review
    def overview(self) -> SecurityOverview:
        org = self.db.get(Organization, self.org_id)
        users_total = self.db.scalar(select(func.count()).select_from(User)) or 0
        users_active = self.db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))) or 0
        users_locked = self.db.scalar(
            select(func.count()).select_from(User).where(User.locked_until.is_not(None), User.locked_until > datetime.now(timezone.utc))
        ) or 0
        users_mfa = self.db.scalar(select(func.count()).select_from(User).where(User.mfa_enabled.is_(True))) or 0
        open_events = self.db.scalar(select(func.count()).select_from(SecurityEvent).where(SecurityEvent.status != "resolved")) or 0
        by_severity = {
            sev: self.db.scalar(
                select(func.count()).select_from(SecurityEvent).where(SecurityEvent.status != "resolved", SecurityEvent.severity == sev)
            ) or 0
            for sev in ("critical", "high", "medium", "low")
        }
        audit_total = self.db.scalar(
            select(func.count()).select_from(SecurityAuditEvent).where(SecurityAuditEvent.organization_id == self.org_id)
        ) or 0
        last_audit = self.db.scalars(
            select(SecurityAuditEvent).where(SecurityAuditEvent.organization_id == self.org_id).order_by(SecurityAuditEvent.seq.desc()).limit(1)
        ).first()
        role_counts = {
            role: self.db.scalar(select(func.count()).select_from(User).where(User.role == role)) or 0
            for role in set(list(ROLE_LABELS.keys()) + [Role.ORG_ADMIN.value])
        }
        role_counts = {(r.value if isinstance(r, Role) else r): count for r, count in role_counts.items() if count}
        recent_events = self.db.scalars(
            select(SecurityEvent).order_by(SecurityEvent.last_seen_at.desc()).limit(5)
        ).all()
        recent_audit = self.db.scalars(
            select(SecurityAuditEvent)
            .where(SecurityAuditEvent.organization_id == self.org_id)
            .order_by(SecurityAuditEvent.seq.desc())
            .limit(8)
        ).all()
        return SecurityOverview(
            organization={"id": str(org.id), "name": org.name, "slug": org.slug} if org else {},
            users={
                "total": users_total,
                "active": users_active,
                "inactive": users_total - users_active,
                "locked": users_locked,
                "mfa_enabled": users_mfa,
            },
            events={"open": open_events, "by_severity": by_severity},
            audit={
                "total": audit_total,
                "last_event_at": last_audit.created_at.isoformat() if last_audit else None,
                "head_hash": last_audit.entry_hash if last_audit else None,
                "last_event_type": last_audit.event_type if last_audit else None,
            },
            recent_events=[SecurityEventRead.model_validate(e) for e in recent_events],
            recent_audit=[AuditEventRead.model_validate(e) for e in recent_audit],
            roles=role_counts,
            mfa_adoption_percent=round((users_mfa / users_total) * 100, 1) if users_total else 0.0,
        )

    def access_review(self) -> AccessReviewResponse:
        now = datetime.now(timezone.utc)
        dormant_before = now - timedelta(days=DORMANT_DAYS)
        users = self.db.scalars(select(User).order_by(User.email.asc())).all()
        items: list[AccessReviewUser] = []
        counts = {"total": len(users), "active": 0, "inactive": 0, "admins": 0, "dormant": 0, "without_mfa": 0, "locked": 0}
        for user in users:
            flags: list[str] = []
            normalized = normalize_role(user.role)
            if user.is_active:
                counts["active"] += 1
            else:
                counts["inactive"] += 1
                flags.append("inactive_account")
            if normalized in (Role.ORG_ADMIN, Role.PLATFORM_ADMIN):
                counts["admins"] += 1
                if not user.mfa_enabled:
                    flags.append("admin_without_mfa")
            if not user.mfa_enabled:
                counts["without_mfa"] += 1
            last = user.last_login_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if user.is_active and (last is None or last < dormant_before):
                counts["dormant"] += 1
                flags.append("dormant" if last is not None else "never_signed_in")
            if user.locked_until is not None:
                locked_until = user.locked_until if user.locked_until.tzinfo else user.locked_until.replace(tzinfo=timezone.utc)
                if locked_until > now:
                    counts["locked"] += 1
                    flags.append("locked")
            items.append(
                AccessReviewUser(
                    id=user.id,
                    email=user.email,
                    full_name=user.full_name,
                    role=normalized.value if normalized else user.role,
                    role_label=role_label(user.role),
                    is_active=user.is_active,
                    mfa_enabled=user.mfa_enabled,
                    last_login_at=user.last_login_at,
                    created_at=user.created_at,
                    flags=flags,
                )
            )
        stale_sessions = self.db.scalar(
            select(func.count()).select_from(UserSession).where(UserSession.expires_at < now, UserSession.revoked_at.is_(None))
        ) or 0
        return AccessReviewResponse(
            generated_at=now,
            organization_id=self.org_id,
            summary=counts,
            users=items,
            inactive_sessions_revoked_suggestion=stale_sessions,
        )

    @staticmethod
    def roles_matrix() -> list[dict]:
        return describe_matrix()
