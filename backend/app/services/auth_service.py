"""Authentication, sessions, MFA and password lifecycle services."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    BadRequestError,
    ForbiddenError,
    NotFoundError,
    RateLimitedError,
    UnauthorizedError,
)
from app.core.field_crypto import decrypt_value, encrypt_value
from app.core.secrets import hash_token
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
    verify_password_dummy,
)
from app.core.tenancy import set_session_organization
from app.models.security import Organization, OrganizationMembership, PasswordResetToken, UserSession
from app.models.user import User
from app.repositories.users import UserRepository
from app.schemas.auth import TokenResponse, UserRead, build_user_read
from app.security.passwords import PasswordPolicyError, validate_password
from app.security.permissions import normalize_role
from app.security.totp import generate_secret, provisioning_uri, verify_totp
from app.services.security_audit import SecurityAuditService
from app.services.security_monitor import SecurityMonitor

SESSION_TOUCH_INTERVAL_SECONDS = 300


@dataclass
class RequestMeta:
    ip_address: str = ""
    user_agent: str = ""
    request_id: str = ""


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.users = UserRepository(db)
        self.settings = get_settings()
        self.audit = SecurityAuditService(db)
        self.monitor = SecurityMonitor(db)

    # ------------------------------------------------------------------ helpers
    def _fail_login(
        self,
        *,
        user: User | None,
        email: str,
        reason: str,
        meta: RequestMeta,
        severity: str = "warning",
        monitor: bool = True,
    ) -> None:
        org = user.organization_id if user is not None else None
        self.audit.record_committed(
            event_type="auth.login_failed",
            outcome="failure",
            severity=severity,
            actor=user,
            actor_email=email,
            ip_address=meta.ip_address,
            user_agent=meta.user_agent,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id) if user is not None else "",
            details={"reason": reason},
            organization_id=org,
        )
        threshold = self.settings.security_denied_event_threshold
        if monitor:
            self.monitor.record_committed(
                "repeated_auth_failures",
                severity="medium",
                description=f"Repeated failed sign-in attempts for {email}",
                dedup_key=f"failed-login:{email.lower()}",
                evidence={"email": email, "ip": meta.ip_address, "reason": reason},
                organization_id=org,
            )
        counts = self._recent_failures(email)
        if counts >= threshold:
            self.monitor.record_committed(
                "repeated_auth_failures",
                severity="high",
                title="Sustained authentication failures",
                description=f"{counts} failed sign-in attempts for {email} within the detection window",
                dedup_key=f"sustained-login-failures:{email.lower()}",
                evidence={"email": email, "count": counts},
                organization_id=org,
            )

    def _recent_failures(self, email: str) -> int:
        from app.models.security import SecurityAuditEvent

        since = datetime.now(timezone.utc) - timedelta(minutes=self.settings.security_event_window_minutes)
        rows = self.db.execute(
            select(SecurityAuditEvent)
            .where(
                SecurityAuditEvent.event_type == "auth.login_failed",
                SecurityAuditEvent.actor_email == email.lower(),
                SecurityAuditEvent.created_at >= since,
            )
            .execution_options(include_all_organizations=True)
        ).scalars().all()
        return len(rows)

    def _effective_role(self, user: User, organization_id: uuid.UUID) -> str:
        membership = self.db.scalars(
            select(OrganizationMembership).where(
                OrganizationMembership.user_id == user.id,
                OrganizationMembership.organization_id == organization_id,
            )
        ).first()
        role = normalize_role(membership.role if membership else user.role)
        return role.value if role else "viewer"

    def _current_org(self, user: User) -> uuid.UUID:
        return self.db.info.get("organization_id") or user.organization_id

    # ------------------------------------------------------------------ login
    def authenticate(
        self,
        email: str,
        password: str,
        *,
        totp_code: str | None = None,
        meta: RequestMeta | None = None,
    ) -> User:
        meta = meta or RequestMeta()
        now = datetime.now(timezone.utc)
        user = self.users.get_by_email(email)
        if user is None:
            verify_password_dummy(password)
            self._fail_login(user=None, email=email, reason="unknown_account", meta=meta)
            raise UnauthorizedError("Invalid email or password")

        if user.locked_until is not None:
            locked_until = user.locked_until
            if locked_until.tzinfo is None:
                locked_until = locked_until.replace(tzinfo=timezone.utc)
            if locked_until > now:
                retry_after = int((locked_until - now).total_seconds()) + 1
                self.audit.record_committed(
                    event_type="auth.login_blocked",
                    outcome="denied",
                    severity="warning",
                    actor=user,
                    actor_email=user.email,
                    ip_address=meta.ip_address,
                    user_agent=meta.user_agent,
                    request_id=meta.request_id,
                    details={"reason": "account_locked", "retry_after": retry_after},
                )
                raise RateLimitedError("Account temporarily locked after repeated failed sign-in attempts", retry_after)
            user.locked_until = None
            user.failed_login_count = 0

        if not verify_password(password, user.hashed_password):
            user.failed_login_count = (user.failed_login_count or 0) + 1
            user.last_failed_login_at = now
            newly_locked = user.failed_login_count >= self.settings.auth_max_failed_attempts
            if newly_locked:
                user.locked_until = now + timedelta(minutes=self.settings.auth_lockout_minutes)
            self.db.commit()
            self._fail_login(user=user, email=user.email, reason="invalid_password", meta=meta)
            if newly_locked:
                retry_after = self.settings.auth_lockout_minutes * 60
                self.monitor.record_committed(
                    "account_locked",
                    severity="high",
                    description=f"Account {user.email} locked after {user.failed_login_count} failed sign-ins",
                    dedup_key=f"account-locked:{user.id}",
                    evidence={"email": user.email, "ip": meta.ip_address, "failed_attempts": user.failed_login_count},
                    organization_id=user.organization_id,
                )
                self.audit.record_committed(
                    event_type="auth.account_locked",
                    outcome="failure",
                    severity="warning",
                    actor=user,
                    ip_address=meta.ip_address,
                    user_agent=meta.user_agent,
                    request_id=meta.request_id,
                    details={"failed_attempts": user.failed_login_count},
                )
                raise RateLimitedError("Account temporarily locked after repeated failed sign-in attempts", retry_after)
            raise UnauthorizedError("Invalid email or password")

        if not user.is_active:
            self._fail_login(user=user, email=user.email, reason="account_disabled", meta=meta, monitor=False)
            raise ForbiddenError("This user account is disabled")

        if user.mfa_enabled:
            if not totp_code:
                raise UnauthorizedError("A multi-factor authentication code is required", {"mfa_required": True})
            try:
                secret = decrypt_value(user.mfa_secret_encrypted or "")
            except ValueError:
                secret = ""
            if not secret or not verify_totp(secret, totp_code, step=self.settings.mfa_window_seconds):
                user.mfa_failed_attempts = (user.mfa_failed_attempts or 0) + 1
                if user.mfa_failed_attempts >= self.settings.auth_max_failed_attempts:
                    user.locked_until = now + timedelta(minutes=self.settings.auth_lockout_minutes)
                self.db.commit()
                self._fail_login(user=user, email=user.email, reason="invalid_mfa_code", meta=meta)
                self.monitor.record_committed(
                    "mfa_failure",
                    severity="medium",
                    description=f"Repeated MFA verification failures for {user.email}",
                    dedup_key=f"mfa-failure:{user.id}",
                    evidence={"email": user.email, "ip": meta.ip_address},
                    organization_id=user.organization_id,
                )
                raise UnauthorizedError("Invalid verification code")

        user.failed_login_count = 0
        user.mfa_failed_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        return user

    def issue_token(self, user: User, meta: RequestMeta | None = None) -> TokenResponse:
        meta = meta or RequestMeta()
        organization_id = user.organization_id
        set_session_organization(self.db, organization_id)
        user.active_role = self._effective_role(user, organization_id)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=self.settings.access_token_expire_minutes)
        session = UserSession(
            user_id=user.id,
            organization_id=organization_id,
            expires_at=expires_at,
            ip_address=meta.ip_address[:64],
            user_agent=meta.user_agent[:255],
            last_seen_at=datetime.now(timezone.utc),
        )
        self.db.add(session)
        self.db.flush()
        token, expires_in = create_access_token(
            subject=str(user.id),
            session_id=str(session.id),
            organization_id=str(organization_id),
            expires_delta=timedelta(minutes=self.settings.access_token_expire_minutes),
        )
        self.audit.record(
            event_type="auth.login",
            outcome="success",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            user_agent=meta.user_agent,
            request_id=meta.request_id,
            resource_type="session",
            resource_id=str(session.id),
            details={"mfa": bool(user.mfa_enabled)},
        )
        self.db.commit()
        return TokenResponse(
            access_token=token,
            expires_in=expires_in,
            user=build_user_read(user),
        )

    # ------------------------------------------------------------------ bearer validation
    def authenticate_token(self, token: str, meta: RequestMeta | None = None) -> User:
        meta = meta or RequestMeta()
        try:
            payload = decode_access_token(token)
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("Access token has expired") from exc
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Invalid access token") from exc
        if payload.get("type") != "access":
            raise UnauthorizedError("Invalid access token")
        subject = payload.get("sub")
        session_id = payload.get("sid")
        if not subject or not session_id:
            raise UnauthorizedError("Invalid access token")
        try:
            user_id = uuid.UUID(str(subject))
            session_uuid = uuid.UUID(str(session_id))
        except ValueError as exc:
            raise UnauthorizedError("Invalid access token") from exc

        session = self.db.get(UserSession, session_uuid)
        now = datetime.now(timezone.utc)
        if session is not None:
            expires_at = session.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if session.revoked_at is not None or expires_at <= now:
                reason = "revoked" if session.revoked_at is not None else "expired"
                self.audit.record_committed(
                    event_type="auth.token_rejected",
                    outcome="denied",
                    severity="warning",
                    actor_email="",
                    ip_address=meta.ip_address,
                    user_agent=meta.user_agent,
                    request_id=meta.request_id,
                    resource_type="session",
                    resource_id=str(session_uuid),
                    details={"reason": reason},
                    organization_id=session.organization_id,
                )
                self.monitor.record_committed(
                    "token_reuse",
                    severity="medium",
                    description=f"A {reason} session token was presented",
                    dedup_key=f"token-reuse:{session_uuid}",
                    evidence={"session_id": str(session_uuid), "ip": meta.ip_address, "reason": reason},
                    organization_id=session.organization_id,
                )
                raise UnauthorizedError("Session is no longer valid")
        if session is None or session.user_id != user_id:
            raise UnauthorizedError("Invalid access token")

        user = self.db.get(User, user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("Could not validate credentials")
        set_session_organization(self.db, session.organization_id)
        user.active_role = self._effective_role(user, session.organization_id)
        user.active_session_id = session.id
        self._touch_session(session, now)
        return user

    def _touch_session(self, session: UserSession, now: datetime) -> None:
        last = session.last_seen_at
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last is None or (now - last).total_seconds() >= SESSION_TOUCH_INTERVAL_SECONDS:
            session.last_seen_at = now
            self.db.commit()

    def get_active_user(self, user_id: uuid.UUID) -> User:
        user = self.db.get(User, user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("Could not validate credentials")
        return user

    # ------------------------------------------------------------------ sessions
    def logout(self, user: User, session_id: uuid.UUID | None, meta: RequestMeta | None = None) -> None:
        meta = meta or RequestMeta()
        if session_id is not None:
            session = self.db.get(UserSession, session_id)
            if session is not None and session.revoked_at is None:
                session.revoked_at = datetime.now(timezone.utc)
                session.revoked_reason = "logout"
        self.audit.record(
            event_type="auth.logout",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            user_agent=meta.user_agent,
            request_id=meta.request_id,
            resource_type="session",
            resource_id=str(session_id) if session_id else "",
        )
        self.db.commit()

    def list_sessions(self, user: User, current_session_id: uuid.UUID | None = None) -> list[UserSession]:
        rows = self.db.execute(
            select(UserSession)
            .where(UserSession.user_id == user.id)
            .order_by(UserSession.created_at.desc())
            .limit(50)
            .execution_options(include_all_organizations=True)
        ).scalars().all()
        for row in rows:
            row.is_current = row.id == current_session_id  # type: ignore[attr-defined]
        return list(rows)

    def revoke_session(self, user: User, session_id: uuid.UUID, meta: RequestMeta | None = None, reason: str = "user_revoked") -> None:
        meta = meta or RequestMeta()
        session = self.db.get(UserSession, session_id)
        if session is None or session.user_id != user.id:
            raise NotFoundError("Session not found")
        if session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            session.revoked_reason = reason
            self.audit.record(
                event_type="auth.session_revoked",
                actor=user,
                actor_role=user.active_role,
                ip_address=meta.ip_address,
                request_id=meta.request_id,
                resource_type="session",
                resource_id=str(session_id),
                details={"reason": reason},
            )
            self.db.commit()

    def revoke_all_sessions(self, user_id: uuid.UUID, *, except_session_id: uuid.UUID | None = None, reason: str = "revoked") -> int:
        now = datetime.now(timezone.utc)
        rows = self.db.execute(
            select(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .execution_options(include_all_organizations=True)
        ).scalars().all()
        count = 0
        for session in rows:
            if except_session_id is not None and session.id == except_session_id:
                continue
            session.revoked_at = now
            session.revoked_reason = reason
            count += 1
        return count

    # ------------------------------------------------------------------ passwords
    def change_password(
        self,
        user: User,
        current_password: str,
        new_password: str,
        *,
        current_session_id: uuid.UUID | None = None,
        meta: RequestMeta | None = None,
    ) -> None:
        meta = meta or RequestMeta()
        if not verify_password(current_password, user.hashed_password):
            self.audit.record_committed(
                event_type="auth.password_change_failed",
                outcome="failure",
                severity="warning",
                actor=user,
                ip_address=meta.ip_address,
                request_id=meta.request_id,
                details={"reason": "invalid_current_password"},
            )
            raise UnauthorizedError("Current password is incorrect")
        if verify_password(new_password, user.hashed_password):
            raise BadRequestError("New password must be different from the current password")
        try:
            validate_password(new_password, email=user.email, full_name=user.full_name)
        except PasswordPolicyError as exc:
            raise BadRequestError(str(exc), {"problems": exc.problems}) from exc
        user.hashed_password = hash_password(new_password)
        user.password_changed_at = datetime.now(timezone.utc)
        user.must_change_password = False
        revoked = self.revoke_all_sessions(user.id, except_session_id=current_session_id, reason="password_changed")
        self.audit.record(
            event_type="auth.password_changed",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id),
            details={"other_sessions_revoked": revoked},
        )
        self.db.commit()

    def request_password_reset(self, email: str, meta: RequestMeta | None = None) -> tuple[str | None, str]:
        """Create a single-use reset token. Returns (token_or_None, generic_message)."""
        meta = meta or RequestMeta()
        generic = "If an active account exists for that email, a password reset has been issued."
        user = self.users.get_by_email(email)
        token: str | None = None
        if user is not None and user.is_active:
            token = secrets.token_urlsafe(32)
            self.db.add(
                PasswordResetToken(
                    user_id=user.id,
                    token_hash=hash_token(token),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=self.settings.password_reset_expire_minutes),
                )
            )
            self.audit.record(
                event_type="auth.password_reset_requested",
                actor=user,
                actor_role=user.active_role,
                ip_address=meta.ip_address,
                request_id=meta.request_id,
                resource_type="user",
                resource_id=str(user.id),
            )
            self.db.commit()
        else:
            self.audit.record_committed(
                event_type="auth.password_reset_requested",
                outcome="noop",
                actor_email=email,
                ip_address=meta.ip_address,
                request_id=meta.request_id,
            )
        return (token if self.settings.reset_token_visible else None), generic

    def reset_password(self, token: str, new_password: str, meta: RequestMeta | None = None) -> None:
        meta = meta or RequestMeta()
        now = datetime.now(timezone.utc)
        record = self.db.scalars(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token))
        ).first()
        if record is None or record.used_at is not None:
            raise BadRequestError("This password reset link is invalid or has already been used")
        expires = record.expires_at if record.expires_at.tzinfo else record.expires_at.replace(tzinfo=timezone.utc)
        if expires <= now:
            raise BadRequestError("This password reset link has expired")
        user = self.db.get(User, record.user_id)
        if user is None or not user.is_active:
            raise BadRequestError("This password reset link is invalid or has already been used")
        try:
            validate_password(new_password, email=user.email, full_name=user.full_name)
        except PasswordPolicyError as exc:
            raise BadRequestError(str(exc), {"problems": exc.problems}) from exc
        set_session_organization(self.db, user.organization_id)
        user.hashed_password = hash_password(new_password)
        user.password_changed_at = now
        user.must_change_password = False
        user.failed_login_count = 0
        user.locked_until = None
        record.used_at = now
        revoked = self.revoke_all_sessions(user.id, reason="password_reset")
        self.audit.record(
            event_type="auth.password_reset_completed",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id),
            details={"sessions_revoked": revoked},
        )
        self.db.commit()

    def issue_admin_reset_token(self, actor: User, target: User, meta: RequestMeta | None = None) -> str:
        meta = meta or RequestMeta()
        token = secrets.token_urlsafe(32)
        self.db.add(
            PasswordResetToken(
                user_id=target.id,
                token_hash=hash_token(token),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=self.settings.password_reset_expire_minutes),
                created_by=actor.id,
            )
        )
        self.audit.record(
            event_type="user.password_reset_issued",
            actor=actor,
            actor_role=actor.active_role,
            actor_email=actor.email,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(target.id),
            details={"target_email": target.email},
        )
        self.db.commit()
        return token

    # ------------------------------------------------------------------ MFA
    def mfa_setup(self, user: User, meta: RequestMeta | None = None) -> dict:
        meta = meta or RequestMeta()
        if user.mfa_enabled:
            raise BadRequestError("Multi-factor authentication is already enabled")
        secret = generate_secret()
        user.mfa_pending_secret_encrypted = encrypt_value(secret)
        self.audit.record(
            event_type="auth.mfa_setup_started",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id),
        )
        self.db.commit()
        return {
            "secret": secret,
            "provisioning_uri": provisioning_uri(secret, user.email, self.settings.mfa_issuer),
            "digits": 6,
            "period": self.settings.mfa_window_seconds,
        }

    def mfa_enable(self, user: User, code: str, meta: RequestMeta | None = None) -> None:
        meta = meta or RequestMeta()
        if user.mfa_enabled:
            raise BadRequestError("Multi-factor authentication is already enabled")
        if not user.mfa_pending_secret_encrypted:
            raise BadRequestError("Start MFA setup before enabling it")
        try:
            secret = decrypt_value(user.mfa_pending_secret_encrypted)
        except ValueError as exc:
            raise BadRequestError("MFA setup must be restarted") from exc
        if not verify_totp(secret, code, step=self.settings.mfa_window_seconds):
            raise BadRequestError("Invalid verification code")
        user.mfa_secret_encrypted = user.mfa_pending_secret_encrypted
        user.mfa_pending_secret_encrypted = None
        user.mfa_enabled = True
        user.mfa_failed_attempts = 0
        self.audit.record(
            event_type="auth.mfa_enabled",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id),
        )
        self.db.commit()

    def mfa_disable(self, user: User, password: str, code: str, meta: RequestMeta | None = None) -> None:
        meta = meta or RequestMeta()
        if not user.mfa_enabled:
            raise BadRequestError("Multi-factor authentication is not enabled")
        if not verify_password(password, user.hashed_password):
            raise UnauthorizedError("Current password is incorrect")
        try:
            secret = decrypt_value(user.mfa_secret_encrypted or "")
        except ValueError:
            secret = ""
        if not secret or not verify_totp(secret, code, step=self.settings.mfa_window_seconds):
            raise UnauthorizedError("Invalid verification code")
        user.mfa_enabled = False
        user.mfa_secret_encrypted = None
        user.mfa_pending_secret_encrypted = None
        self.audit.record(
            event_type="auth.mfa_disabled",
            actor=user,
            actor_role=user.active_role,
            ip_address=meta.ip_address,
            request_id=meta.request_id,
            resource_type="user",
            resource_id=str(user.id),
        )
        self.db.commit()

    def current_organization(self, db: Session, user: User) -> Organization | None:
        org_id = db.info.get("organization_id") or user.organization_id
        return db.get(Organization, org_id)
