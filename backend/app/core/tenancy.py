"""Organization (tenant) context and query-level isolation.

Every aggregate-root table carries ``organization_id``. Request handlers set the
organization on the database session (``Session.info["organization_id"]``); a
``do_orm_execute`` listener then adds ``with_loader_criteria`` to every SELECT, UPDATE
and DELETE so rows from other organizations are invisible and untouchable. New
tenant-scoped rows are stamped with the active organization in ``before_flush``.

Background workers and CLI commands run without a tenant context ("system context")
and see every organization; rows they insert land in the default organization unless
an organization is assigned explicitly.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

from sqlalchemy import ForeignKey, Uuid, event
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, with_loader_criteria

DEFAULT_ORGANIZATION_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_ORGANIZATION_NAME = "Default Organization"
DEFAULT_ORGANIZATION_SLUG = "default"

TENANT_INFO_KEY = "organization_id"
# Set to True on a statement (execution_options) to bypass tenant filtering, e.g. platform admin reports.
INCLUDE_ALL_ORGANIZATIONS = "include_all_organizations"

_active_organization: ContextVar[uuid.UUID | None] = ContextVar("sentinel_organization", default=None)


class TenantScopedMixin:
    """Adds the owning organization to an aggregate-root table."""

    @declared_attr
    def organization_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            Uuid(as_uuid=True),
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
            default=lambda: current_organization() or DEFAULT_ORGANIZATION_ID,
            server_default=str(DEFAULT_ORGANIZATION_ID),
            index=True,
        )


def current_organization() -> uuid.UUID | None:
    """Organization bound to the current task / request (``None`` = system context)."""
    return _active_organization.get()


def bind_organization(organization_id: uuid.UUID | None) -> None:
    """Bind the current task to an organization. Call ``reset_organization`` in a finally block."""
    _active_organization.set(organization_id)


def reset_organization(token=None) -> None:
    _active_organization.set(None)


def set_session_organization(db: Session, organization_id: uuid.UUID | None) -> None:
    """Bind a SQLAlchemy session (and the async context) to one organization."""
    if organization_id is None:
        db.info.pop(TENANT_INFO_KEY, None)
    else:
        db.info[TENANT_INFO_KEY] = organization_id
    _active_organization.set(organization_id)


def clear_session_organization(db: Session) -> None:
    db.info.pop(TENANT_INFO_KEY, None)
    _active_organization.set(None)


def session_organization(db: Session) -> uuid.UUID | None:
    value = db.info.get(TENANT_INFO_KEY)
    if value is None:
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def tenant_filter_active(db: Session) -> bool:
    """True when the session is bound to a single organization (not the default/system context)."""
    return session_organization(db) is not None


def _bypass(execute_state) -> bool:
    options = execute_state.execution_options or {}
    return bool(options.get(INCLUDE_ALL_ORGANIZATIONS)) or execute_state.is_column_load or execute_state.is_relationship_load


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(execute_state) -> None:
    organization_id = session_organization(execute_state.session)
    if organization_id is None or _bypass(execute_state):
        return
    if not (execute_state.is_select or execute_state.is_update or execute_state.is_delete):
        return
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScopedMixin,
            lambda cls: cls.organization_id == organization_id,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _stamp_tenant(session: Session, _flush_context, _instances) -> None:
    organization_id = session_organization(session)
    if organization_id is None:
        organization_id = current_organization()
    for obj in session.new:
        if isinstance(obj, TenantScopedMixin) and getattr(obj, "organization_id", None) is None:
            obj.organization_id = organization_id or DEFAULT_ORGANIZATION_ID
