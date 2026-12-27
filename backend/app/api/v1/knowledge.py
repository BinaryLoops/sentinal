from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.knowledge.audit import can_view_document, is_admin, record_audit
from app.knowledge.evaluation import evaluate, load_latest_results
from app.knowledge.extract import DocumentValidationError
from app.knowledge.gaps import KnowledgeGapService
from app.knowledge.incident_context import build_incident_context
from app.knowledge.ingestion import KnowledgeIngestionService
from app.knowledge.retrieval import KnowledgeRetriever
from app.models.enums import (
    KnowledgeDocumentStatus,
    KnowledgeFeedbackKind,
    KnowledgeGapPriority,
    KnowledgeGapStatus,
    KnowledgeIngestionStatus,
    KnowledgeSourceType,
)
from app.models.incident import Incident
from app.models.knowledge import (
    KnowledgeAuditLog,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentService,
    KnowledgeDocumentVersion,
    KnowledgeFeedback,
    KnowledgeGap,
    KnowledgeQuery,
)
from app.models.service import Service
from app.models.user import User
from app.schemas.knowledge import (
    KnowledgeAuditRead,
    KnowledgeChunkOutline,
    KnowledgeDocumentCreate,
    KnowledgeDocumentDetail,
    KnowledgeDocumentRead,
    KnowledgeDocumentUpdate,
    KnowledgeEvaluationResponse,
    KnowledgeFeedbackCounts,
    KnowledgeFeedbackCreate,
    KnowledgeFeedbackDocumentSummary,
    KnowledgeFeedbackRead,
    KnowledgeFeedbackSummary,
    KnowledgeGapListResponse,
    KnowledgeGapRead,
    KnowledgeGapScanResponse,
    KnowledgeGapUpdate,
    KnowledgeIngestResponse,
    KnowledgeReingestText,
    KnowledgeReference,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeServiceRead,
    KnowledgeVersionRead,
)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _require_admin(user: User) -> None:
    if not is_admin(user):
        raise ForbiddenError("Only administrators can manage knowledge documents, gaps and evaluations.")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_uuid_csv(value: str | None) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for item in _parse_csv(value):
        try:
            ids.append(uuid.UUID(item))
        except ValueError as exc:
            raise BadRequestError(f"Invalid service id '{item}'.") from exc
    return ids


def _parse_source_type(value: str | None) -> KnowledgeSourceType:
    try:
        return KnowledgeSourceType((value or "runbook").strip())
    except ValueError as exc:
        allowed = ", ".join(item.value for item in KnowledgeSourceType)
        raise BadRequestError(f"Unknown source_type. Allowed: {allowed}.") from exc


def _parse_access(value: str | None) -> str:
    clean = (value or "organization").strip()
    if clean not in {"organization", "restricted"}:
        raise BadRequestError("access_level must be 'organization' or 'restricted'.")
    return clean


def _can_access_document(document: KnowledgeDocument, user: User) -> bool:
    return can_view_document(document, user)


def _serialize_documents(db: DbSession, documents: list[KnowledgeDocument], *, detail: KnowledgeDocument | None = None) -> list[KnowledgeDocumentRead]:
    settings = get_settings()
    if not documents:
        return []
    ids = [document.id for document in documents]
    versions = db.scalars(
        select(KnowledgeDocumentVersion).where(
            KnowledgeDocumentVersion.document_id.in_(ids),
            KnowledgeDocumentVersion.is_current.is_(True),
        )
    ).all()
    version_by_doc = {version.document_id: version for version in versions}
    version_ids = [version.id for version in versions]
    chunk_counts: dict[uuid.UUID, int] = {}
    if version_ids:
        for version_id, count in db.execute(
            select(KnowledgeChunk.version_id, func.count()).where(KnowledgeChunk.version_id.in_(version_ids)).group_by(KnowledgeChunk.version_id)
        ).all():
            chunk_counts[version_id] = int(count)
    service_map: dict[uuid.UUID, list[KnowledgeServiceRead]] = {}
    for document_id, service_id, service_name in db.execute(
        select(KnowledgeDocumentService.document_id, Service.id, Service.name)
        .join(Service, Service.id == KnowledgeDocumentService.service_id)
        .where(KnowledgeDocumentService.document_id.in_(ids))
        .order_by(Service.name)
    ).all():
        service_map.setdefault(document_id, []).append(KnowledgeServiceRead(id=service_id, name=service_name))
    feedback_map: dict[uuid.UUID, dict[str, int]] = {}
    for document_id, kind, count in db.execute(
        select(KnowledgeFeedback.document_id, KnowledgeFeedback.kind, func.count())
        .where(KnowledgeFeedback.document_id.in_(ids))
        .group_by(KnowledgeFeedback.document_id, KnowledgeFeedback.kind)
    ).all():
        feedback_map.setdefault(document_id, {})[getattr(kind, "value", str(kind))] = int(count)
    creator_ids = {document.created_by for document in documents if document.created_by}
    emails: dict[uuid.UUID, str] = {}
    if creator_ids:
        for user_id, email in db.execute(select(User.id, User.email).where(User.id.in_(creator_ids))).all():
            emails[user_id] = email
    now = datetime.now(timezone.utc)
    items: list[KnowledgeDocumentRead] = []
    for document in documents:
        current = version_by_doc.get(document.id)
        counts = feedback_map.get(document.id, {})
        total_feedback = sum(counts.values())
        review_reference = _aware(document.last_reviewed_at or document.created_at)
        stale = bool(review_reference and (now - review_reference).days > settings.knowledge_stale_days)
        item = KnowledgeDocumentRead(
            id=document.id,
            title=document.title,
            source_type=getattr(document.source_type, "value", str(document.source_type)),
            source_ref=document.source_ref,
            summary=document.summary,
            tags=list(document.tags or []),
            access_level=getattr(document.access_level, "value", str(document.access_level)),
            allowed_roles=list(document.allowed_roles or []),
            status=getattr(document.status, "value", str(document.status)),
            ingestion_status=getattr(document.ingestion_status, "value", str(document.ingestion_status)),
            current_version=document.current_version,
            content_checksum=document.content_checksum,
            language=document.language,
            last_reviewed_at=document.last_reviewed_at,
            review_flagged_at=document.review_flagged_at,
            created_at=document.created_at,
            updated_at=document.updated_at,
            created_by_email=emails.get(document.created_by) if document.created_by else None,
            services=service_map.get(document.id, []),
            chunk_count=chunk_counts.get(current.id, 0) if current else 0,
            stale=stale,
            feedback=KnowledgeFeedbackCounts(
                useful=counts.get("useful", 0),
                not_useful=counts.get("not_useful", 0),
                outdated=counts.get("outdated", 0),
                incorrect=counts.get("incorrect", 0),
                missing=counts.get("missing", 0),
                total=total_feedback,
            ),
            current_version_detail=KnowledgeVersionRead.model_validate(current) if current else None,
        )
        items.append(item)
    if detail is not None and items:
        full = items[0]
        versions = db.scalars(
            select(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.document_id == detail.id).order_by(KnowledgeDocumentVersion.version.desc())
        ).all()
        outline: list[KnowledgeChunkOutline] = []
        current = version_by_doc.get(detail.id)
        if current is not None:
            chunks = db.scalars(
                select(KnowledgeChunk).where(KnowledgeChunk.version_id == current.id).order_by(KnowledgeChunk.chunk_index)
            ).all()
            for chunk in chunks:
                preview = " ".join(chunk.content.split())[:220]
                outline.append(
                    KnowledgeChunkOutline(
                        id=chunk.id,
                        chunk_index=chunk.chunk_index,
                        heading_path=chunk.heading_path,
                        section_title=chunk.section_title,
                        page_number=chunk.page_number,
                        char_start=chunk.char_start,
                        char_end=chunk.char_end,
                        token_count=chunk.token_count,
                        checksum=chunk.checksum,
                        preview=preview,
                    )
                )
        detail_model = KnowledgeDocumentDetail(
            **full.model_dump(),
            versions=[KnowledgeVersionRead.model_validate(version) for version in versions],
            chunks=outline,
        )
        return [detail_model]
    return items


def _document_response(db: DbSession, document: KnowledgeDocument, *, outcome: str, version, duplicate: bool = False, duplicate_of=None, warnings=None) -> KnowledgeIngestResponse:
    document = db.get(KnowledgeDocument, document.id) or document
    db.refresh(document)
    serialized = _serialize_documents(db, [document])[0]
    return KnowledgeIngestResponse(
        document=serialized,
        version=KnowledgeVersionRead.model_validate(version) if version is not None else None,
        outcome=outcome,
        duplicate=duplicate,
        duplicate_of=duplicate_of,
        warnings=warnings or [],
    )


def _visible_document(db: DbSession, document_id: uuid.UUID, user: User) -> KnowledgeDocument:
    document = db.get(KnowledgeDocument, document_id)
    if document is None or not _can_access_document(document, user):
        raise NotFoundError("Knowledge document not found")
    return document


# ---------------------------------------------------------------------- documents
@router.get("/documents", response_model=list[KnowledgeDocumentRead])
def list_documents(
    db: DbSession,
    user: CurrentUser,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    source_type: Optional[str] = Query(default=None),
    service_id: Optional[uuid.UUID] = Query(default=None),
    tag: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(KnowledgeDocument)
    if status_filter:
        stmt = stmt.where(KnowledgeDocument.status == status_filter)
        if status_filter == KnowledgeDocumentStatus.archived.value and not is_admin(user):
            return []
    elif not is_admin(user):
        stmt = stmt.where(KnowledgeDocument.status != KnowledgeDocumentStatus.archived.value)
    else:
        stmt = stmt.where(KnowledgeDocument.status != KnowledgeDocumentStatus.archived.value)
    if source_type:
        stmt = stmt.where(KnowledgeDocument.source_type == _parse_source_type(source_type).value)
    if service_id:
        stmt = stmt.where(
            KnowledgeDocument.id.in_(
                select(KnowledgeDocumentService.document_id).where(KnowledgeDocumentService.service_id == service_id)
            )
        )
    if tag:
        stmt = stmt.where(KnowledgeDocument.tags.contains([tag.strip().lower()]))
    if q:
        stmt = stmt.where(or_(KnowledgeDocument.title.ilike(f"%{q}%"), KnowledgeDocument.source_ref.ilike(f"%{q}%")))
    documents = db.scalars(stmt.order_by(KnowledgeDocument.updated_at.desc()).limit(limit).offset(offset)).all()
    documents = [document for document in documents if _can_access_document(document, user)]
    return _serialize_documents(db, documents)


@router.post("/documents", response_model=KnowledgeIngestResponse, status_code=status.HTTP_201_CREATED)
def create_document_from_text(payload: KnowledgeDocumentCreate, db: DbSession, user: CurrentUser):
    _require_admin(user)
    service = KnowledgeIngestionService(db)
    outcome = service.ingest_text(
        payload.content,
        title=payload.title,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        tags=payload.tags,
        service_ids=[str(item) for item in payload.service_ids],
        summary=payload.summary,
        access_level=payload.access_level,
        allowed_roles=payload.allowed_roles,
        actor=user,
    )
    db.commit()
    return _document_response(
        db,
        outcome.document,
        outcome=outcome.outcome,
        version=outcome.version,
        duplicate=outcome.outcome == "duplicate",
        duplicate_of=outcome.duplicate_of,
        warnings=outcome.warnings,
    )


@router.post("/documents/upload", response_model=KnowledgeIngestResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    db: DbSession,
    user: CurrentUser,
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    source_type: str = Form(default="runbook"),
    source_ref: Optional[str] = Form(default=None),
    summary: Optional[str] = Form(default=None),
    tags: Optional[str] = Form(default=None),
    service_ids: Optional[str] = Form(default=None),
    access_level: str = Form(default="organization"),
    allowed_roles: Optional[str] = Form(default=None),
):
    _require_admin(user)
    settings = get_settings()
    data = await file.read(settings.knowledge_max_upload_bytes + 1)
    filename = file.filename
    mime_type = file.content_type
    await file.close()
    if len(data) > settings.knowledge_max_upload_bytes:
        limit_mb = settings.knowledge_max_upload_bytes / (1024 * 1024)
        raise DocumentValidationError(
            f"The document is larger than the {limit_mb:g} MB limit.",
            details={"max_bytes": settings.knowledge_max_upload_bytes},
        )
    service = KnowledgeIngestionService(db)
    outcome = service.ingest_file(
        data,
        filename=filename,
        mime_type=mime_type,
        title=title,
        source_type=_parse_source_type(source_type),
        source_ref=source_ref,
        tags=_parse_csv(tags),
        service_ids=_parse_csv(service_ids),
        summary=summary,
        access_level=_parse_access(access_level),
        allowed_roles=_parse_csv(allowed_roles),
        actor=user,
    )
    db.commit()
    return _document_response(
        db,
        outcome.document,
        outcome=outcome.outcome,
        version=outcome.version,
        duplicate=outcome.outcome == "duplicate",
        duplicate_of=outcome.duplicate_of,
        warnings=outcome.warnings,
    )


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
def get_document(document_id: uuid.UUID, db: DbSession, user: CurrentUser):
    document = _visible_document(db, document_id, user)
    return _serialize_documents(db, [document], detail=document)[0]


@router.patch("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
def update_document(document_id: uuid.UUID, payload: KnowledgeDocumentUpdate, db: DbSession, user: CurrentUser):
    _require_admin(user)
    document = db.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    changes: dict = {}
    data = payload.model_dump(exclude_unset=True)
    ingestion = KnowledgeIngestionService(db)
    if "title" in data and data["title"] is not None:
        document.title = data["title"].strip()[:300]
        changes["title"] = document.title
    if "source_type" in data and data["source_type"] is not None:
        document.source_type = KnowledgeSourceType(data["source_type"])
        changes["source_type"] = document.source_type.value
    if "source_ref" in data:
        document.source_ref = (data["source_ref"] or "").strip()[:500] or None
        changes["source_ref"] = document.source_ref
    if "summary" in data:
        document.summary = (data["summary"] or "").strip() or None
        changes["summary"] = bool(document.summary)
    if "tags" in data and data["tags"] is not None:
        document.tags = ingestion._clean_tags(data["tags"])
        changes["tags"] = document.tags
    if "service_ids" in data and data["service_ids"] is not None:
        resolved = ingestion._resolve_services(data["service_ids"])
        ingestion._set_services(document, resolved)
        changes["service_ids"] = [str(item) for item in resolved]
    access_changed = False
    if "access_level" in data and data["access_level"] is not None:
        before = getattr(document.access_level, "value", str(document.access_level))
        document.access_level = data["access_level"]
        access_changed = before != data["access_level"]
        changes["access_level"] = data["access_level"]
    if "allowed_roles" in data:
        roles = data["allowed_roles"] if data["allowed_roles"] is not None else []
        document.allowed_roles = sorted({str(role).strip().lower() for role in roles if str(role).strip()})
        changes["allowed_roles"] = document.allowed_roles
        if document.allowed_roles:
            access_changed = True
    if getattr(document.access_level, "value", str(document.access_level)) == "organization":
        document.allowed_roles = []
    status_changed = False
    if "status" in data and data["status"] is not None:
        new_status = KnowledgeDocumentStatus(data["status"])
        before = getattr(document.status, "value", str(document.status))
        document.status = new_status
        status_changed = before != new_status.value
        changes["status"] = new_status.value
        now = datetime.now(timezone.utc)
        if new_status == KnowledgeDocumentStatus.active:
            document.last_reviewed_at = now
            document.review_flagged_at = None
        elif new_status == KnowledgeDocumentStatus.needs_review:
            document.review_flagged_at = document.review_flagged_at or now
    document.updated_by = user.id
    actions = []
    if access_changed:
        actions.append("document.access_changed")
    if status_changed:
        actions.append("document.status_changed")
    if not actions:
        actions.append("document.updated")
    for action in actions:
        record_audit(
            db,
            actor=user,
            action=action,
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={"changes": changes},
        )
    db.commit()
    db.refresh(document)
    return _serialize_documents(db, [document], detail=document)[0]


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    mode: str = Query(default="archive", pattern="^(archive|delete)$"),
):
    _require_admin(user)
    document = db.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    title = document.title
    if mode == "archive":
        document.status = KnowledgeDocumentStatus.archived
        document.updated_by = user.id
        record_audit(
            db,
            actor=user,
            action="document.archived",
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={"title": title, "version": document.current_version},
        )
        db.commit()
        return {"archived": True, "id": str(document.id)}
    record_audit(
        db,
        actor=user,
        action="document.deleted",
        entity_type="knowledge_document",
        entity_id=None,
        document_id=None,
        details={"document_id": str(document.id), "title": title, "version": document.current_version},
    )
    db.delete(document)
    db.commit()
    return {"deleted": True, "id": str(document_id)}


@router.post("/documents/{document_id}/reingest", response_model=KnowledgeIngestResponse)
def reingest_text_document(document_id: uuid.UUID, payload: KnowledgeReingestText, db: DbSession, user: CurrentUser):
    _require_admin(user)
    document = db.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    outcome = KnowledgeIngestionService(db).reingest_text(
        document, payload.content, actor=user, source_ref=payload.source_ref, title=payload.title
    )
    db.commit()
    return _document_response(db, outcome.document, outcome=outcome.outcome, version=outcome.version, warnings=outcome.warnings)


@router.post("/documents/{document_id}/reingest/upload", response_model=KnowledgeIngestResponse)
async def reingest_file_document(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    source_ref: Optional[str] = Form(default=None),
):
    _require_admin(user)
    settings = get_settings()
    document = db.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    data = await file.read(settings.knowledge_max_upload_bytes + 1)
    filename, mime_type = file.filename, file.content_type
    await file.close()
    if len(data) > settings.knowledge_max_upload_bytes:
        raise DocumentValidationError(
            "The document is larger than the upload limit.",
            details={"max_bytes": settings.knowledge_max_upload_bytes},
        )
    outcome = KnowledgeIngestionService(db).reingest_file(
        document, data, filename=filename, mime_type=mime_type, actor=user, source_ref=source_ref, title=title
    )
    db.commit()
    return _document_response(db, outcome.document, outcome=outcome.outcome, version=outcome.version, warnings=outcome.warnings)


@router.post("/documents/{document_id}/reprocess", response_model=KnowledgeIngestResponse)
def reprocess_document(document_id: uuid.UUID, db: DbSession, user: CurrentUser):
    _require_admin(user)
    document = db.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    outcome = KnowledgeIngestionService(db).reprocess(document, user)
    db.commit()
    return _document_response(db, outcome.document, outcome=outcome.outcome, version=outcome.version, warnings=outcome.warnings)


# ---------------------------------------------------------------------- search
@router.post("/search", response_model=KnowledgeSearchResponse)
def search_knowledge(payload: KnowledgeSearchRequest, db: DbSession, user: CurrentUser):
    retriever = KnowledgeRetriever(db)
    query = payload.query.strip()
    extra_terms: list[str] = []
    extra_service_ids: list[uuid.UUID] = []
    if payload.incident_id is not None:
        incident = db.get(Incident, payload.incident_id)
        if incident is None:
            raise NotFoundError("Incident not found")
        context = build_incident_context(db, incident, None)
        query = f"{query} | {context.query_text}" if query else context.query_text
        query = query[:1900]
        extra_terms = context.terms
        extra_service_ids = context.service_ids
    if not query:
        raise BadRequestError("Enter a search query or choose an incident.")
    outcome = retriever.search(
        query,
        user=user,
        top_k=payload.top_k,
        min_score=payload.min_score,
        filters=payload.filters.model_dump(exclude_none=True) if payload.filters else None,
        weights=payload.weights.model_dump(exclude_none=True) if payload.weights else None,
        mode=payload.mode,
        incident_id=payload.incident_id,
        extra_terms=extra_terms,
        extra_service_ids=extra_service_ids,
    )
    db.commit()
    return KnowledgeSearchResponse(
        query_id=outcome.query_id,
        results=[KnowledgeReference.model_validate(item) for item in outcome.references],
        degraded=outcome.degraded,
        mode=outcome.mode,
        weights=outcome.weights,
        latency_ms=outcome.latency_ms,
        candidate_count=outcome.candidate_count,
        top_k=outcome.top_k,
        min_score=outcome.min_score,
        empty_reason=outcome.empty_reason,
    )


# ---------------------------------------------------------------------- feedback
@router.post("/feedback", response_model=KnowledgeFeedbackRead, status_code=status.HTTP_201_CREATED)
def submit_feedback(payload: KnowledgeFeedbackCreate, db: DbSession, user: CurrentUser):
    kind = KnowledgeFeedbackKind(payload.kind)
    document: KnowledgeDocument | None = None
    chunk: KnowledgeChunk | None = None
    if payload.chunk_id is not None:
        chunk = db.get(KnowledgeChunk, payload.chunk_id)
        if chunk is None:
            raise NotFoundError("Knowledge chunk not found")
        if payload.document_id is not None and payload.document_id != chunk.document_id:
            raise BadRequestError("chunk_id does not belong to document_id.")
        document = db.get(KnowledgeDocument, chunk.document_id)
    elif payload.document_id is not None:
        document = db.get(KnowledgeDocument, payload.document_id)
    if document is not None and not _can_access_document(document, user):
        raise NotFoundError("Knowledge document not found")
    if kind == KnowledgeFeedbackKind.missing:
        if payload.query_id is None and not (payload.comment or "").strip():
            raise BadRequestError("Feedback of kind 'missing' needs a query_id or a comment describing what is missing.")
    elif document is None:
        raise BadRequestError("document_id or chunk_id is required for this feedback kind.")
    query_record: KnowledgeQuery | None = None
    if payload.query_id is not None:
        query_record = db.get(KnowledgeQuery, payload.query_id)
        if query_record is None:
            raise NotFoundError("Retrieval query not found")
    comment = (payload.comment or "").strip()[:2000] or None
    feedback = KnowledgeFeedback(
        query_id=payload.query_id,
        document_id=document.id if document is not None else None,
        chunk_id=chunk.id if chunk is not None else None,
        incident_id=payload.incident_id or (query_record.incident_id if query_record is not None else None),
        user_id=user.id,
        kind=kind,
        comment=comment,
    )
    db.add(feedback)
    db.flush()
    if document is not None and kind in (KnowledgeFeedbackKind.outdated, KnowledgeFeedbackKind.incorrect):
        if document.status == KnowledgeDocumentStatus.active:
            document.status = KnowledgeDocumentStatus.needs_review
            document.review_flagged_at = feedback.created_at or datetime.now(timezone.utc)
        document.updated_by = user.id
        record_audit(
            db,
            actor=user,
            action="document.flagged_by_feedback",
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={"feedback_id": str(feedback.id), "kind": kind.value, "comment": comment, "version": document.current_version},
        )
    record_audit(
        db,
        actor=user,
        action="feedback.submitted",
        entity_type="knowledge_feedback",
        entity_id=feedback.id,
        document_id=document.id if document is not None else None,
        details={
            "kind": kind.value,
            "query_id": str(payload.query_id) if payload.query_id else None,
            "chunk_id": str(payload.chunk_id) if payload.chunk_id else None,
            "comment": comment,
        },
    )
    db.commit()
    db.refresh(feedback)
    return KnowledgeFeedbackRead(
        id=feedback.id,
        query_id=feedback.query_id,
        document_id=feedback.document_id,
        document_title=document.title if document is not None else None,
        chunk_id=feedback.chunk_id,
        incident_id=feedback.incident_id,
        user_email=user.email,
        kind=getattr(feedback.kind, "value", str(feedback.kind)),
        comment=feedback.comment,
        created_at=feedback.created_at,
    )


@router.get("/feedback/summary", response_model=KnowledgeFeedbackSummary)
def feedback_summary(db: DbSession, user: CurrentUser, days: int = Query(default=90, ge=1, le=365)):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    totals: dict[str, int] = {}
    for kind, count in db.execute(select(KnowledgeFeedback.kind, func.count()).group_by(KnowledgeFeedback.kind)).all():
        totals[getattr(kind, "value", str(kind))] = int(count)
    rows = db.execute(
        select(
            KnowledgeFeedback.document_id,
            KnowledgeFeedback.kind,
            func.count(),
        )
        .where(KnowledgeFeedback.document_id.is_not(None))
        .group_by(KnowledgeFeedback.document_id, KnowledgeFeedback.kind)
    ).all()
    by_doc: dict[uuid.UUID, dict[str, int]] = {}
    for document_id, kind, count in rows:
        by_doc.setdefault(document_id, {})[getattr(kind, "value", str(kind))] = int(count)
    documents_out: list[KnowledgeFeedbackDocumentSummary] = []
    if by_doc:
        docs = db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.id.in_(list(by_doc)))).all()
        for document in docs:
            if not _can_access_document(document, user):
                continue
            counts = by_doc.get(document.id, {})
            useful = counts.get("useful", 0)
            not_useful = counts.get("not_useful", 0)
            flagged = counts.get("outdated", 0) + counts.get("incorrect", 0)
            decided = useful + not_useful + flagged
            documents_out.append(
                KnowledgeFeedbackDocumentSummary(
                    document_id=str(document.id),
                    title=document.title,
                    status=getattr(document.status, "value", str(document.status)),
                    useful=useful,
                    not_useful=not_useful,
                    outdated=counts.get("outdated", 0),
                    incorrect=counts.get("incorrect", 0),
                    useful_rate=round(useful / decided, 4) if decided else None,
                    flagged=flagged,
                )
            )
        documents_out.sort(key=lambda item: (-(item.flagged), -(item.useful_rate or 0), item.title))
    missing_queries: list[dict] = []
    zero_rows = db.execute(
        select(KnowledgeQuery.normalized_query, func.count(), func.max(KnowledgeQuery.created_at), func.min(KnowledgeQuery.query_text))
        .where(KnowledgeQuery.created_at >= cutoff, KnowledgeQuery.result_count == 0)
        .group_by(KnowledgeQuery.normalized_query)
        .order_by(func.count().desc())
        .limit(10)
    ).all()
    for normalized, count, last_at, sample in zero_rows:
        missing_queries.append({"source": "zero_result_query", "query": sample, "count": int(count), "last_seen_at": last_at.isoformat() if last_at else None})
    for comment, count, last_at in db.execute(
        select(KnowledgeFeedback.comment, func.count(), func.max(KnowledgeFeedback.created_at))
        .where(KnowledgeFeedback.kind == KnowledgeFeedbackKind.missing.value, KnowledgeFeedback.created_at >= cutoff)
        .group_by(KnowledgeFeedback.comment)
        .order_by(func.count().desc())
        .limit(10)
    ).all():
        if comment:
            missing_queries.append({"source": "feedback", "query": comment, "count": int(count), "last_seen_at": last_at.isoformat() if last_at else None})
    recent_rows = db.execute(
        select(KnowledgeFeedback, KnowledgeDocument.title, User.email)
        .outerjoin(KnowledgeDocument, KnowledgeDocument.id == KnowledgeFeedback.document_id)
        .outerjoin(User, User.id == KnowledgeFeedback.user_id)
        .order_by(KnowledgeFeedback.created_at.desc())
        .limit(40)
    ).all()
    recent: list[KnowledgeFeedbackRead] = []
    for feedback, title, email in recent_rows:
        if feedback.document_id is not None and feedback.document_id in by_doc:
            document = db.get(KnowledgeDocument, feedback.document_id)
            if document is not None and not _can_access_document(document, user):
                continue
        recent.append(
            KnowledgeFeedbackRead(
                id=feedback.id,
                query_id=feedback.query_id,
                document_id=feedback.document_id,
                document_title=title,
                chunk_id=feedback.chunk_id,
                incident_id=feedback.incident_id,
                user_email=email,
                kind=getattr(feedback.kind, "value", str(feedback.kind)),
                comment=feedback.comment,
                created_at=feedback.created_at,
            )
        )
        if len(recent) >= 20:
            break
    query_total = db.scalar(select(func.count()).select_from(KnowledgeQuery).where(KnowledgeQuery.created_at >= cutoff)) or 0
    zero_total = db.scalar(select(func.count()).select_from(KnowledgeQuery).where(KnowledgeQuery.created_at >= cutoff, KnowledgeQuery.result_count == 0)) or 0
    used_total = db.scalar(select(func.count()).select_from(KnowledgeQuery).where(KnowledgeQuery.created_at >= cutoff, KnowledgeQuery.used_in_report.is_(True))) or 0
    avg_latency = db.scalar(select(func.avg(KnowledgeQuery.latency_ms)).where(KnowledgeQuery.created_at >= cutoff))
    retrieval = {
        "days": days,
        "queries": int(query_total),
        "zero_result_queries": int(zero_total),
        "zero_result_rate": round(zero_total / query_total, 4) if query_total else 0.0,
        "used_in_report": int(used_total),
        "avg_latency_ms": round(float(avg_latency), 2) if avg_latency is not None else 0.0,
    }
    return KnowledgeFeedbackSummary(
        totals=totals,
        total=sum(totals.values()),
        documents=documents_out[:25],
        missing_queries=missing_queries[:15],
        recent=recent,
        retrieval=retrieval,
    )


# ---------------------------------------------------------------------- gaps
@router.post("/gaps/scan", response_model=KnowledgeGapScanResponse)
def scan_gaps(db: DbSession, user: CurrentUser):
    _require_admin(user)
    summary = KnowledgeGapService(db).scan()
    record_audit(
        db,
        actor=user,
        action="gaps.scanned",
        entity_type="knowledge_gap",
        details={
            "detected": summary.detected,
            "created": summary.created,
            "updated": summary.updated,
            "reopened": summary.reopened,
            "by_type": summary.by_type,
        },
    )
    db.commit()
    return KnowledgeGapScanResponse(
        detected=summary.detected,
        created=summary.created,
        updated=summary.updated,
        reopened=summary.reopened,
        unchanged=summary.unchanged,
        by_type=summary.by_type,
        by_priority=summary.by_priority,
        scanned_at=summary.scanned_at,
    )


@router.get("/gaps", response_model=KnowledgeGapListResponse)
def list_gaps(
    db: DbSession,
    user: CurrentUser,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    gap_type: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
):
    stmt = select(KnowledgeGap)
    if status_filter and status_filter != "all":
        stmt = stmt.where(KnowledgeGap.status == status_filter)
    if gap_type:
        stmt = stmt.where(KnowledgeGap.gap_type == gap_type)
    if priority:
        stmt = stmt.where(KnowledgeGap.priority == priority)
    gaps = db.scalars(stmt).all()
    priority_order = {"high": 0, "medium": 1, "low": 2}
    status_order = {"open": 0, "acknowledged": 1, "resolved": 2, "dismissed": 3}
    visible: list[KnowledgeGap] = []
    for gap in gaps:
        evidence = gap.evidence or {}
        if not is_admin(user) and gap.gap_type.value == "stale_document" and evidence.get("document_id"):
            try:
                document = db.get(KnowledgeDocument, uuid.UUID(str(evidence["document_id"])))
            except ValueError:
                document = None
            if document is not None and not _can_access_document(document, user):
                continue
        visible.append(gap)
    visible.sort(
        key=lambda gap: (
            status_order.get(getattr(gap.status, "value", str(gap.status)), 9),
            priority_order.get(getattr(gap.priority, "value", str(gap.priority)), 9),
            -gap.occurrences,
            -(gap.last_detected_at.timestamp() if gap.last_detected_at else 0),
        )
    )
    items = visible[:limit]
    return KnowledgeGapListResponse(items=[KnowledgeGapRead.model_validate(gap) for gap in items], total=len(visible))


@router.patch("/gaps/{gap_id}", response_model=KnowledgeGapRead)
def review_gap(gap_id: uuid.UUID, payload: KnowledgeGapUpdate, db: DbSession, user: CurrentUser):
    _require_admin(user)
    gap = db.get(KnowledgeGap, gap_id)
    if gap is None:
        raise NotFoundError("Knowledge gap not found")
    before = {"status": getattr(gap.status, "value", str(gap.status)), "priority": getattr(gap.priority, "value", str(gap.priority))}
    new_status = KnowledgeGapStatus(payload.status) if payload.status is not None else gap.status
    new_priority = KnowledgeGapPriority(payload.priority) if payload.priority is not None else None
    KnowledgeGapService(db).review(gap, status=new_status, priority=new_priority, note=payload.resolution_note, actor=user)
    record_audit(
        db,
        actor=user,
        action="gap.reviewed",
        entity_type="knowledge_gap",
        entity_id=gap.id,
        details={
            "before": before,
            "after": {
                "status": getattr(gap.status, "value", str(gap.status)),
                "priority": getattr(gap.priority, "value", str(gap.priority)),
            },
            "resolution_note": payload.resolution_note,
        },
    )
    db.commit()
    db.refresh(gap)
    return KnowledgeGapRead.model_validate(gap)


# ---------------------------------------------------------------------- evaluation and audit
@router.get("/evaluation", response_model=KnowledgeEvaluationResponse)
def evaluation_status(user: CurrentUser):
    result = load_latest_results()
    if result is None:
        return KnowledgeEvaluationResponse(available=False)
    return KnowledgeEvaluationResponse(
        available=True,
        generated_at=result.get("generated_at"),
        dataset=result.get("dataset"),
        metrics=result.get("metrics", {}),
        ablations=result.get("ablations", {}),
        latency=result.get("latency", {}),
        per_query=result.get("per_query", []),
        baseline=result.get("baseline", {}),
        regression=result.get("regression", {}),
    )


@router.post("/evaluation/run", response_model=KnowledgeEvaluationResponse)
def run_evaluation(db: DbSession, user: CurrentUser):
    _require_admin(user)
    result = evaluate(db, write_files=False)
    record_audit(
        db,
        actor=user,
        action="evaluation.run",
        entity_type="knowledge_evaluation",
        details={"dataset": result.get("dataset"), "metrics": result.get("metrics")},
    )
    db.commit()
    return KnowledgeEvaluationResponse(
        available=True,
        generated_at=result.get("generated_at"),
        dataset=result.get("dataset"),
        metrics=result.get("metrics", {}),
        ablations=result.get("ablations", {}),
        latency=result.get("latency", {}),
        per_query=result.get("per_query", []),
        baseline=result.get("baseline", {}),
        regression=result.get("regression", {}),
    )


@router.get("/audit", response_model=list[KnowledgeAuditRead])
def list_audit(
    db: DbSession,
    user: CurrentUser,
    action: Optional[str] = Query(default=None),
    document_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
):
    _require_admin(user)
    stmt = select(KnowledgeAuditLog).order_by(KnowledgeAuditLog.created_at.desc()).limit(limit)
    if action:
        stmt = stmt.where(KnowledgeAuditLog.action == action)
    if document_id:
        stmt = stmt.where(KnowledgeAuditLog.document_id == document_id)
    rows = db.scalars(stmt).all()
    return [KnowledgeAuditRead.model_validate(row) for row in rows]
