"""Access policy helpers and append-only knowledge audit logging."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models.enums import KnowledgeAccessLevel
from app.models.knowledge import KnowledgeAuditLog, KnowledgeDocument
from app.models.user import User
from app.security.permissions import Role, effective_role, normalize_role, role_aliases


def is_admin(user: User | None) -> bool:
    if user is None:
        return False
    return normalize_role(effective_role(user)) in (Role.PLATFORM_ADMIN, Role.ORG_ADMIN)


def can_view_document(document: KnowledgeDocument, user: User | None) -> bool:
    if is_admin(user):
        return True
    if document.access_level == KnowledgeAccessLevel.organization:
        return True
    if user is None:
        return False
    role = normalize_role(effective_role(user))
    return bool(role_aliases(role) & set(document.allowed_roles or []))


def record_audit(
    db: Session,
    *,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    details: dict | None = None,
) -> KnowledgeAuditLog:
    entry = KnowledgeAuditLog(
        actor_id=actor.id if actor is not None else None,
        actor_email=actor.email if actor is not None else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        document_id=document_id,
        details=details or {},
    )
    db.add(entry)
    return entry
