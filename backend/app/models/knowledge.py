import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    KnowledgeAccessLevel,
    KnowledgeDocumentStatus,
    KnowledgeFeedbackKind,
    KnowledgeGapPriority,
    KnowledgeGapStatus,
    KnowledgeGapType,
    KnowledgeIngestionStatus,
    KnowledgeSourceType,
    str_enum,
)


class KnowledgeDocument(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A logical operational knowledge document with versioned content and an access policy."""

    __tablename__ = "knowledge_documents"

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_type: Mapped[KnowledgeSourceType] = mapped_column(
        str_enum(KnowledgeSourceType), nullable=False
    )
    source_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    access_level: Mapped[KnowledgeAccessLevel] = mapped_column(
        str_enum(KnowledgeAccessLevel), default=KnowledgeAccessLevel.organization, nullable=False
    )
    allowed_roles: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[KnowledgeDocumentStatus] = mapped_column(
        str_enum(KnowledgeDocumentStatus), default=KnowledgeDocumentStatus.active, nullable=False
    )
    ingestion_status: Mapped[KnowledgeIngestionStatus] = mapped_column(
        str_enum(KnowledgeIngestionStatus), default=KnowledgeIngestionStatus.pending, nullable=False
    )
    current_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    content_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_flagged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    versions: Mapped[list["KnowledgeDocumentVersion"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="KnowledgeDocumentVersion.version"
    )
    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    service_links: Mapped[list["KnowledgeDocumentService"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    creator: Mapped["User | None"] = relationship(foreign_keys=[created_by])
    updater: Mapped["User | None"] = relationship(foreign_keys=[updated_by])


class KnowledgeDocumentService(Base):
    """Many-to-many association between a document and the services it describes."""

    __tablename__ = "knowledge_document_services"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), primary_key=True
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    document: Mapped[KnowledgeDocument] = relationship(back_populates="service_links")
    service: Mapped["Service"] = relationship()


class KnowledgeDocumentVersion(UUIDPrimaryKeyMixin, Base):
    """An immutable content version of a knowledge document."""

    __tablename__ = "knowledge_document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version", name="uq_knowledge_version"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    source_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pages: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    ingestion_status: Mapped[KnowledgeIngestionStatus] = mapped_column(
        str_enum(KnowledgeIngestionStatus), default=KnowledgeIngestionStatus.pending, nullable=False
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    embedding_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="versions")
    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="version", cascade="all, delete-orphan"
    )


class KnowledgeChunk(UUIDPrimaryKeyMixin, Base):
    """A retrievable chunk with provenance, lexical index and embedding."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("version_id", "chunk_index", name="uq_knowledge_chunk_index"),
        Index("ix_knowledge_chunks_lexical_vector", "lexical_vector", postgresql_using="gin"),
        Index("ix_knowledge_chunks_document_version", "document_id", "version_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_document_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    section_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_metadata: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    lexical_vector: Mapped[str | None] = mapped_column(TSVECTOR, nullable=True)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    embedding_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")
    version: Mapped[KnowledgeDocumentVersion] = relationship(back_populates="chunks")


class KnowledgeQuery(UUIDPrimaryKeyMixin, Base):
    """A persisted retrieval event with its score breakdown and outcome flags."""

    __tablename__ = "knowledge_queries"

    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_query: Mapped[str] = mapped_column(String(1000), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    investigation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), nullable=True
    )
    filters: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    weights: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    top_k: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    min_score: Mapped[float] = mapped_column(Float, default=0.15, nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="hybrid", nullable=False)
    results: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    degraded: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    used_in_report: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cited_reference_ids: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class KnowledgeFeedback(UUIDPrimaryKeyMixin, Base):
    """User feedback on retrieved knowledge, tied to the query and source chunk."""

    __tablename__ = "knowledge_feedback"

    query_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_queries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_chunks.id", ondelete="SET NULL"), nullable=True
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[KnowledgeFeedbackKind] = mapped_column(
        str_enum(KnowledgeFeedbackKind), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class KnowledgeGap(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """A detected knowledge coverage gap with review workflow state."""

    __tablename__ = "knowledge_gaps"

    gap_key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    gap_type: Mapped[KnowledgeGapType] = mapped_column(str_enum(KnowledgeGapType), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str | None] = mapped_column(String(300), nullable=True)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    priority: Mapped[KnowledgeGapPriority] = mapped_column(
        str_enum(KnowledgeGapPriority), default=KnowledgeGapPriority.medium, nullable=False
    )
    status: Mapped[KnowledgeGapStatus] = mapped_column(
        str_enum(KnowledgeGapStatus), default=KnowledgeGapStatus.open, nullable=False
    )
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class KnowledgeAuditLog(UUIDPrimaryKeyMixin, Base):
    """Append-only audit trail for knowledge actions."""

    __tablename__ = "knowledge_audit_log"

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
