"""Knowledge ingestion: validation, deduplication, versioning and indexing."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.knowledge.audit import record_audit
from app.knowledge.chunking import chunk_document
from app.knowledge.embeddings import EmbeddingError, encode_vector, get_embedding_provider
from app.knowledge.extract import (
    DocumentValidationError,
    ExtractedDocument,
    extract_document,
    extract_pasted_text,
)
from app.models.enums import (
    KnowledgeAccessLevel,
    KnowledgeDocumentStatus,
    KnowledgeIngestionStatus,
    KnowledgeSourceType,
)
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentService,
    KnowledgeDocumentVersion,
)
from app.models.service import Service
from app.models.user import User
from app.security.prompt_guard import scan_untrusted
from app.services.security_monitor import SecurityMonitor


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _max_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:2000]


@dataclass
class IngestOutcome:
    document: KnowledgeDocument
    version: KnowledgeDocumentVersion | None
    outcome: str  # created | duplicate | unchanged | updated
    duplicate_of: uuid.UUID | None = None
    warnings: list[str] = field(default_factory=list)


class KnowledgeIngestionService:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings or get_settings()

    # ------------------------------------------------------------------ metadata helpers
    def _clean_tags(self, tags: list[str] | None) -> list[str]:
        cleaned: list[str] = []
        for tag in tags or []:
            value = str(tag).strip().lower()
            if value and value not in cleaned:
                cleaned.append(value[:40])
        if len(cleaned) > 20:
            raise BadRequestError("At most 20 tags are allowed.")
        return cleaned

    def _resolve_services(self, service_ids: list[str] | list[uuid.UUID] | None) -> list[uuid.UUID]:
        resolved: list[uuid.UUID] = []
        for raw in service_ids or []:
            try:
                service_id = raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
            except ValueError as exc:
                raise BadRequestError(f"Invalid service id '{raw}'.") from exc
            if service_id not in resolved:
                resolved.append(service_id)
        if resolved:
            found = set(self.db.scalars(select(Service.id).where(Service.id.in_(resolved))).all())
            missing = [str(item) for item in resolved if item not in found]
            if missing:
                raise BadRequestError("Unknown service id(s) for knowledge document.", details={"missing": missing})
        return resolved

    def _validate_title(self, title: str | None, fallback: str) -> str:
        value = (title or fallback or "").strip()
        if not value:
            raise BadRequestError("A document title is required.")
        return value[:300]

    def _set_services(self, document: KnowledgeDocument, service_ids: list[uuid.UUID]) -> None:
        self.db.execute(delete(KnowledgeDocumentService).where(KnowledgeDocumentService.document_id == document.id))
        for service_id in service_ids:
            self.db.add(KnowledgeDocumentService(document_id=document.id, service_id=service_id))

    def _find_duplicate(self, checksum: str, exclude_document_id: uuid.UUID | None = None) -> KnowledgeDocument | None:
        stmt = select(KnowledgeDocument).where(
            KnowledgeDocument.content_checksum == checksum,
            KnowledgeDocument.ingestion_status == KnowledgeIngestionStatus.ready,
        )
        if exclude_document_id is not None:
            stmt = stmt.where(KnowledgeDocument.id != exclude_document_id)
        return self.db.scalars(stmt.order_by(KnowledgeDocument.created_at).limit(1)).first()

    # ------------------------------------------------------------------ chunk + embed
    def _build_chunks(self, extracted: ExtractedDocument, pages: list[tuple[int, str]] | None):
        drafts = chunk_document(
            extracted.text,
            fmt=extracted.format,
            pages=pages,
            max_chars=self.settings.knowledge_chunk_size,
            overlap=self.settings.knowledge_chunk_overlap,
        )
        if not drafts:
            raise DocumentValidationError("No indexable paragraphs were found in the document.")
        embedder = get_embedding_provider(self.settings)
        texts = [f"{draft.heading_path}\n{draft.content}" if draft.heading_path else draft.content for draft in drafts]
        vectors = embedder.embed(texts)
        if len(vectors) != len(drafts):
            raise RuntimeError("Embedding provider returned the wrong number of vectors.")
        for vector in vectors:
            if len(vector) != embedder.dimension:
                raise RuntimeError("Embedding provider returned a vector with an unexpected dimension.")
        return drafts, vectors, embedder

    def _index_version(self, document: KnowledgeDocument, version: KnowledgeDocumentVersion, extracted: ExtractedDocument, pages) -> bool:
        """Chunk, embed and replace the version's chunks. Returns True on success."""
        version.attempts += 1
        version.ingestion_status = KnowledgeIngestionStatus.processing
        version.error_message = None
        if document.current_version == 0:
            document.ingestion_status = KnowledgeIngestionStatus.processing
        self.db.flush()
        try:
            drafts, vectors, embedder = self._build_chunks(extracted, pages)
        except Exception as exc:  # noqa: BLE001 - record every indexing failure on the version
            return self._mark_failed(document, version, exc)

        now = _utcnow()
        self.db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.version_id == version.id))
        for draft, vector in zip(drafts, vectors):
            lexical_source = f"{draft.heading_path}\n{draft.content}" if draft.heading_path else draft.content
            chunk = KnowledgeChunk(
                document_id=document.id,
                version_id=version.id,
                chunk_index=draft.chunk_index,
                heading_path=draft.heading_path,
                section_title=draft.section_title,
                content=draft.content,
                char_start=draft.char_start,
                char_end=draft.char_end,
                page_number=draft.page_number,
                token_count=draft.token_count,
                checksum=draft.checksum,
                chunk_metadata=draft.metadata,
                lexical_vector=func.to_tsvector("english", lexical_source),
                embedding=encode_vector(vector),
                embedding_provider=embedder.provider,
                embedding_model=embedder.model,
                embedding_dimension=embedder.dimension,
            )
            self.db.add(chunk)
        version.ingestion_status = KnowledgeIngestionStatus.ready
        version.error_message = None
        version.chunk_count = len(drafts)
        version.embedding_provider = embedder.provider
        version.embedding_model = embedder.model
        version.embedding_dimension = embedder.dimension
        version.processed_at = now

        self.db.execute(
            KnowledgeDocumentVersion.__table__.update()
            .where(KnowledgeDocumentVersion.document_id == document.id, KnowledgeDocumentVersion.id != version.id)
            .values(is_current=False)
        )
        version.is_current = True
        document.current_version = version.version
        document.content_checksum = version.checksum
        document.language = version.language
        document.ingestion_status = KnowledgeIngestionStatus.ready
        document.last_reviewed_at = now
        document.review_flagged_at = None
        document.updated_by = version.created_by
        self.db.flush()
        return True

    def _mark_failed(self, document: KnowledgeDocument, version: KnowledgeDocumentVersion, exc: Exception) -> bool:
        version.ingestion_status = KnowledgeIngestionStatus.failed
        version.error_message = _max_error(exc)
        if document.current_version == 0:
            # First version of a new document: keep it addressable so it can be reprocessed.
            version.is_current = True
            document.current_version = version.version
        document.ingestion_status = KnowledgeIngestionStatus.failed
        self.db.flush()
        return False

    def _new_version(self, document: KnowledgeDocument, extracted: ExtractedDocument, checksum: str, actor: User | None) -> KnowledgeDocumentVersion:
        version = KnowledgeDocumentVersion(
            document_id=document.id,
            version=document.current_version + 1 if document.current_version >= 1 else 1,
            checksum=checksum,
            source_filename=extracted.source_filename,
            mime_type=extracted.mime_type,
            size_bytes=len(extracted.text.encode("utf-8")),
            raw_text=extracted.text,
            language=extracted.language,
            page_count=extracted.page_count,
            pages=([{"page": number, "text": text} for number, text in extracted.pages] if extracted.pages else None),
            ingestion_status=KnowledgeIngestionStatus.pending,
            attempts=0,
            chunk_count=0,
            is_current=False,
            created_by=actor.id if actor is not None else None,
        )
        for existing in document.versions:
            existing.is_current = False
        document.versions.append(version)
        return version

    # ------------------------------------------------------------------ public operations
    def ingest_file(
        self,
        data: bytes,
        *,
        filename: str | None,
        mime_type: str | None,
        title: str | None,
        source_type: KnowledgeSourceType | str,
        source_ref: str | None,
        tags: list[str] | None,
        service_ids: list[str] | None,
        summary: str | None,
        access_level: KnowledgeAccessLevel | str,
        allowed_roles: list[str] | None,
        actor: User | None,
    ) -> IngestOutcome:
        extracted = extract_document(data, filename, mime_type, settings=self.settings)
        return self._ingest_extracted(
            extracted,
            title=title,
            source_type=source_type,
            source_ref=source_ref,
            tags=tags,
            service_ids=service_ids,
            summary=summary,
            access_level=access_level,
            allowed_roles=allowed_roles,
            actor=actor,
        )

    def ingest_text(
        self,
        text: str,
        *,
        title: str,
        source_type: KnowledgeSourceType | str,
        source_ref: str | None,
        tags: list[str] | None,
        service_ids: list[str] | None,
        summary: str | None,
        access_level: KnowledgeAccessLevel | str,
        allowed_roles: list[str] | None,
        actor: User | None,
    ) -> IngestOutcome:
        extracted = extract_pasted_text(text, settings=self.settings, title=title)
        return self._ingest_extracted(
            extracted,
            title=title,
            source_type=source_type,
            source_ref=source_ref,
            tags=tags,
            service_ids=service_ids,
            summary=summary,
            access_level=access_level,
            allowed_roles=allowed_roles,
            actor=actor,
        )

    def _ingest_extracted(
        self,
        extracted: ExtractedDocument,
        *,
        title: str | None,
        source_type: KnowledgeSourceType | str,
        source_ref: str | None,
        tags: list[str] | None,
        service_ids: list[str] | None,
        summary: str | None,
        access_level: KnowledgeAccessLevel | str,
        allowed_roles: list[str] | None,
        actor: User | None,
    ) -> IngestOutcome:
        from app.knowledge.text import content_checksum

        checksum = content_checksum(extracted.text)
        findings = scan_untrusted(f"{title or ''}\n{extracted.text}")
        if findings:
            warning = (
                "Prompt-injection patterns detected; content is neutralized before being sent to AI prompts."
            )
            if warning not in extracted.warnings:
                extracted.warnings = [*extracted.warnings, warning]
            SecurityMonitor(self.db).record(
                "prompt_injection",
                severity="high",
                description="Knowledge document contains prompt-injection patterns.",
                dedup_key=f"knowledge.prompt_injection:{checksum[:24]}",
                evidence={
                    "patterns": findings[:8],
                    "filename": extracted.source_filename,
                    "title": (title or "")[:120],
                    "document_checksum": checksum,
                },
            )
        duplicate = self._find_duplicate(checksum)
        if duplicate is not None:
            return IngestOutcome(
                document=duplicate,
                version=self.current_version(duplicate),
                outcome="duplicate",
                duplicate_of=duplicate.id,
                warnings=extracted.warnings,
            )
        service_type = KnowledgeSourceType(source_type)
        access = KnowledgeAccessLevel(access_level)
        roles = sorted({str(role).strip().lower() for role in (allowed_roles or []) if str(role).strip()})
        document = KnowledgeDocument(
            title=self._validate_title(
                title,
                Path(extracted.source_filename).stem if extracted.source_filename else "Untitled document",
            ),
            source_type=service_type,
            source_ref=(source_ref or "").strip()[:500] or None,
            summary=(summary or "").strip() or None,
            tags=self._clean_tags(tags),
            access_level=access,
            allowed_roles=roles if access == KnowledgeAccessLevel.restricted else [],
            status=KnowledgeDocumentStatus.active,
            ingestion_status=KnowledgeIngestionStatus.pending,
            current_version=0,
            content_checksum=checksum,
            language=extracted.language,
            created_by=actor.id if actor is not None else None,
            updated_by=actor.id if actor is not None else None,
        )
        self.db.add(document)
        self.db.flush()
        resolved_services = self._resolve_services(service_ids)
        self._set_services(document, resolved_services)
        version = self._new_version(document, extracted, checksum, actor)
        self.db.flush()
        ok = self._index_version(document, version, extracted, self._pages_from_version(version))
        record_audit(
            self.db,
            actor=actor,
            action="document.uploaded" if ok else "document.ingestion_failed",
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={
                "version": version.version,
                "checksum": checksum,
                "source_type": service_type.value,
                "mime_type": extracted.mime_type,
                "size_bytes": version.size_bytes,
                "chunks": version.chunk_count,
                "error": version.error_message,
            },
        )
        self.db.flush()
        return IngestOutcome(
            document=document,
            version=version,
            outcome="created" if ok else "failed",
            warnings=extracted.warnings,
        )

    def reingest_file(
        self,
        document: KnowledgeDocument,
        data: bytes,
        *,
        filename: str | None,
        mime_type: str | None,
        actor: User | None,
        source_ref: str | None = None,
        title: str | None = None,
    ) -> IngestOutcome:
        extracted = extract_document(data, filename, mime_type, settings=self.settings)
        return self._reingest_extracted(document, extracted, actor=actor, source_ref=source_ref, title=title)

    def reingest_text(
        self,
        document: KnowledgeDocument,
        text: str,
        *,
        actor: User | None,
        source_ref: str | None = None,
        title: str | None = None,
    ) -> IngestOutcome:
        extracted = extract_pasted_text(text, settings=self.settings, title=title or document.title)
        return self._reingest_extracted(document, extracted, actor=actor, source_ref=source_ref, title=title)

    def _reingest_extracted(
        self,
        document: KnowledgeDocument,
        extracted: ExtractedDocument,
        *,
        actor: User | None,
        source_ref: str | None,
        title: str | None,
    ) -> IngestOutcome:
        from app.knowledge.text import content_checksum

        checksum = content_checksum(extracted.text)
        current = self.current_version(document)
        if checksum == document.content_checksum and document.ingestion_status == KnowledgeIngestionStatus.ready:
            return IngestOutcome(document=document, version=current, outcome="unchanged", warnings=extracted.warnings)
        other = self._find_duplicate(checksum, exclude_document_id=document.id)
        if other is not None:
            raise ConflictError(
                "The same content already exists in another knowledge document.",
                details={"document_id": str(other.id), "title": other.title},
            )
        if title:
            document.title = self._validate_title(title, document.title)
        if source_ref is not None:
            document.source_ref = source_ref.strip()[:500] or None
        version = self._new_version(document, extracted, checksum, actor)
        self.db.flush()
        ok = self._index_version(document, version, extracted, self._pages_from_version(version))
        record_audit(
            self.db,
            actor=actor,
            action="document.version_added" if ok else "document.ingestion_failed",
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={
                "version": version.version,
                "checksum": checksum,
                "previous_version": document.current_version,
                "chunks": version.chunk_count,
                "error": version.error_message,
            },
        )
        self.db.flush()
        return IngestOutcome(document=document, version=version, outcome="updated" if ok else "failed", warnings=extracted.warnings)

    def reprocess(self, document: KnowledgeDocument, actor: User | None) -> IngestOutcome:
        version = self.current_version(document)
        if version is None:
            raise NotFoundError("This document has no version to reprocess.")
        extracted = ExtractedDocument(
            text=version.raw_text,
            mime_type=version.mime_type,
            source_filename=version.source_filename,
            format=self._format_for(version),
            pages=self._pages_from_version(version),
            page_count=version.page_count,
            language=version.language or "unknown",
        )
        ok = self._index_version(document, version, extracted, self._pages_from_version(version))
        record_audit(
            self.db,
            actor=actor,
            action="document.reprocessed" if ok else "document.ingestion_failed",
            entity_type="knowledge_document",
            entity_id=document.id,
            document_id=document.id,
            details={"version": version.version, "attempts": version.attempts, "chunks": version.chunk_count, "error": version.error_message},
        )
        self.db.flush()
        return IngestOutcome(
            document=document,
            version=version,
            outcome="reprocessed" if ok else "failed",
            warnings=[],
        )

    # ------------------------------------------------------------------ lookups
    @staticmethod
    def _format_for(version: KnowledgeDocumentVersion) -> str:
        if version.mime_type == "application/pdf":
            return "pdf"
        if version.mime_type == "text/markdown":
            return "markdown"
        return "text"

    @staticmethod
    def _pages_from_version(version: KnowledgeDocumentVersion) -> list[tuple[int, str]] | None:
        pages = getattr(version, "pages", None)
        if not pages:
            return None
        return [(int(item["page"]), str(item["text"])) for item in pages]

    @staticmethod
    def current_version(document: KnowledgeDocument) -> KnowledgeDocumentVersion | None:
        for version in document.versions:
            if version.is_current and version.version == document.current_version:
                return version
        for version in document.versions:
            if version.version == document.current_version:
                return version
        return None

    def reprocess_failed_version(self, version: KnowledgeDocumentVersion, document: KnowledgeDocument, actor: User | None) -> IngestOutcome:
        return self.reprocess(document, actor)
