import uuid
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.exceptions import UnauthorizedError
from app.core.request_context import request_meta
from app.db.session import get_db
from app.models.user import User
from app.services.auth_service import AuthService

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Paste the access_token returned by POST /api/v1/auth/login",
)

DbSession = Annotated[Session, Depends(get_db)]


def extract_bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def authenticate_request(request: Request, db: Session) -> User:
    """Resolve the authenticated user once per request and bind the session's organization."""
    cached = getattr(request.state, "current_user", None)
    if cached is not None:
        return cached
    token = extract_bearer_token(request)
    if not token:
        raise UnauthorizedError("Not authenticated")
    service = AuthService(db)
    user = service.authenticate_token(token, request_meta(request))
    request.state.current_user = user
    request.state.session_id = getattr(user, "active_session_id", None)
    request.state.organization_id = db.info.get("organization_id")
    return user


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Not authenticated")
    return authenticate_request(request, db)


CurrentUser = Annotated[User, Depends(get_current_user)]
