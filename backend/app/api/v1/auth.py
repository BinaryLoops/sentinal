import uuid

from fastapi import APIRouter, Request

from app.api.deps import CurrentUser, DbSession
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    MfaCodeRequest,
    MfaDisableRequest,
    MfaSetupResponse,
    ResetPasswordRequest,
    SessionRead,
    TokenResponse,
    UserRead,
    build_user_read,
)
from app.services.auth_service import AuthService
from app.core.request_context import request_meta

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse, summary="Exchange email and password (and TOTP code when MFA is enabled) for a bearer token")
def login(payload: LoginRequest, request: Request, db: DbSession) -> TokenResponse:
    service = AuthService(db)
    meta = request_meta(request)
    user = service.authenticate(payload.email, payload.password, totp_code=payload.totp_code, meta=meta)
    return service.issue_token(user, meta)


@router.post("/logout", status_code=204, summary="Revoke the current session")
def logout(request: Request, user: CurrentUser, db: DbSession) -> None:
    AuthService(db).logout(user, getattr(request.state, "session_id", None), request_meta(request))


@router.get("/me", response_model=UserRead, summary="Return the authenticated user with effective role and permissions")
def read_me(user: CurrentUser) -> UserRead:
    return build_user_read(user)


@router.post("/change-password", status_code=204, summary="Change the current user's password and revoke other sessions")
def change_password(payload: ChangePasswordRequest, request: Request, user: CurrentUser, db: DbSession) -> None:
    AuthService(db).change_password(
        user,
        payload.current_password,
        payload.new_password,
        current_session_id=getattr(request.state, "session_id", None),
        meta=request_meta(request),
    )


@router.post("/forgot-password", response_model=ForgotPasswordResponse, summary="Request a single-use password reset token")
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: DbSession) -> ForgotPasswordResponse:
    token, message = AuthService(db).request_password_reset(payload.email, request_meta(request))
    return ForgotPasswordResponse(message=message, reset_token=token)


@router.post("/reset-password", status_code=204, summary="Complete a password reset with a single-use token")
def reset_password(payload: ResetPasswordRequest, request: Request, db: DbSession) -> None:
    AuthService(db).reset_password(payload.token, payload.new_password, request_meta(request))


@router.get("/sessions", response_model=list[SessionRead], summary="List the current user's sessions")
def list_own_sessions(request: Request, user: CurrentUser, db: DbSession) -> list[SessionRead]:
    sessions = AuthService(db).list_sessions(user, getattr(request.state, "session_id", None))
    return [SessionRead.model_validate(item) for item in sessions]


@router.delete("/sessions/{session_id}", status_code=204, summary="Revoke one of the current user's sessions")
def revoke_own_session(session_id: uuid.UUID, request: Request, user: CurrentUser, db: DbSession) -> None:
    AuthService(db).revoke_session(user, session_id, request_meta(request))


@router.post("/mfa/setup", response_model=MfaSetupResponse, summary="Start TOTP multi-factor authentication enrolment")
def mfa_setup(request: Request, user: CurrentUser, db: DbSession) -> MfaSetupResponse:
    return MfaSetupResponse(**AuthService(db).mfa_setup(user, request_meta(request)))


@router.post("/mfa/enable", status_code=204, summary="Confirm TOTP enrolment with a verification code")
def mfa_enable(payload: MfaCodeRequest, request: Request, user: CurrentUser, db: DbSession) -> None:
    AuthService(db).mfa_enable(user, payload.code, request_meta(request))


@router.post("/mfa/disable", status_code=204, summary="Disable multi-factor authentication with password and code")
def mfa_disable(payload: MfaDisableRequest, request: Request, user: CurrentUser, db: DbSession) -> None:
    AuthService(db).mfa_disable(user, payload.password, payload.code, request_meta(request))
