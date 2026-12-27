from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SourceType = Literal["runbook", "postmortem", "architecture", "vendor_doc", "sop", "internal_note", "other"]
AccessLevel = Literal["organization", "restricted"]
DocumentStatus = Literal["active", "needs_review", "archived"]
FeedbackKind = Literal["useful", "not_useful", "outdated", "incorrect", "missing"]
GapStatus = Literal["open", "acknowledged", "resolved", "dismissed"]
GapPriority = Literal["high", "medium", "low"]
RetrievalMode = Literal["hybrid", "lexical", "semantic", "keyword"]


class KnowledgeServiceRead(BaseModel):
    id: uuid.UUID
    name: str


class KnowledgeVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    checksum: str
    source_filename: str | None = None
    mime_type: str
    size_bytes: int
    language: str | None = None
    page_count: int | None = None
    ingestion_status: str
    error_message: str | None = None
    attempts: int
    chunk_count: int
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimension: int | None = None
    is_current: bool
    created_at: datetime
    processed_at: datetime | None = None


class KnowledgeChunkOutline(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chunk_index: int
    heading_path: str
    section_title: str | None = None
    page_number: int | None = None
    char_start: int
    char_end: int
    token_count: int
    checksum: str
    preview: str = ""


class KnowledgeFeedbackCounts(BaseModel):
    useful: int = 0
    not_useful: int = 0
    outdated: int = 0
    incorrect: int = 0
    missing: int = 0
    total: int = 0


class KnowledgeDocumentRead(BaseModel):
    id: uuid.UUID
    title: str
    source_type: str
    source_ref: str | None = None
    summary: str | None = None
    tags: list[str] = []
    access_level: str
    allowed_roles: list[str] = []
    status: str
    ingestion_status: str
    current_version: int
    content_checksum: str
    language: str | None = None
    last_reviewed_at: datetime | None = None
    review_flagged_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    created_by_email: str | None = None
    services: list[KnowledgeServiceRead] = []
    chunk_count: int = 0
    stale: bool = False
    feedback: KnowledgeFeedbackCounts = KnowledgeFeedbackCounts()
    current_version_detail: KnowledgeVersionRead | None = None


class KnowledgeDocumentDetail(KnowledgeDocumentRead):
    versions: list[KnowledgeVersionRead] = []
    chunks: list[KnowledgeChunkOutline] = []


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=20)
    source_type: SourceType = "runbook"
    source_ref: str | None = Field(default=None, max_length=500)
    summary: str | None = Field(default=None, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    service_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    access_level: AccessLevel = "organization"
    allowed_roles: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("allowed_roles")
    @classmethod
    def _roles(cls, values: list[str]) -> list[str]:
        return sorted({value.strip().lower() for value in values if value.strip()})


class KnowledgeDocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    source_type: SourceType | None = None
    source_ref: str | None = Field(default=None, max_length=500)
    summary: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = Field(default=None, max_length=20)
    service_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    access_level: AccessLevel | None = None
    allowed_roles: list[str] | None = Field(default=None, max_length=10)
    status: DocumentStatus | None = None


class KnowledgeReingestText(BaseModel):
    content: str = Field(min_length=20)
    title: str | None = Field(default=None, max_length=300)
    source_ref: str | None = Field(default=None, max_length=500)


class KnowledgeIngestResponse(BaseModel):
    document: KnowledgeDocumentRead
    version: KnowledgeVersionRead | None = None
    outcome: str
    duplicate: bool = False
    duplicate_of: uuid.UUID | None = None
    warnings: list[str] = []


class KnowledgeFilters(BaseModel):
    service_id: uuid.UUID | None = None
    source_type: list[SourceType] | None = None
    tags: list[str] = Field(default_factory=list, max_length=10)
    status: list[DocumentStatus] | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class KnowledgeWeights(BaseModel):
    lexical: float | None = Field(default=None, ge=0, le=1)
    semantic: float | None = Field(default=None, ge=0, le=1)
    keyword: float | None = Field(default=None, ge=0, le=1)


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(default="", max_length=2000)
    incident_id: uuid.UUID | None = None
    top_k: int | None = Field(default=None, ge=1, le=25)
    min_score: float | None = Field(default=None, ge=0, le=1)
    filters: KnowledgeFilters | None = None
    weights: KnowledgeWeights | None = None
    mode: RetrievalMode = "hybrid"


class KnowledgeReference(BaseModel):
    model_config = ConfigDict(extra="allow")

    reference: str
    document_id: str
    document_title: str
    source_type: str
    source_ref: str | None = None
    version: int
    document_status: str | None = None
    chunk_id: str
    chunk_index: int
    heading_path: str = ""
    section_title: str | None = None
    page_number: int | None = None
    snippet: str
    content: str | None = None
    score: float
    breakdown: dict = {}
    weights: dict = {}
    matched_terms: list[str] = []
    trust_reasons: list[str] = []
    reason: str = ""
    retrieved_at: str | None = None


class KnowledgeSearchResponse(BaseModel):
    query_id: uuid.UUID | None = None
    results: list[KnowledgeReference]
    degraded: list[str] = []
    mode: str
    weights: dict = {}
    latency_ms: int = 0
    candidate_count: int = 0
    top_k: int
    min_score: float
    empty_reason: str | None = None

    @field_validator("results", mode="before")
    @classmethod
    def _coerce_results(cls, value):
        return value or []


class KnowledgeFeedbackCreate(BaseModel):
    query_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    incident_id: uuid.UUID | None = None
    kind: FeedbackKind
    comment: str | None = Field(default=None, max_length=2000)


class KnowledgeFeedbackRead(BaseModel):
    id: uuid.UUID
    query_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    document_title: str | None = None
    chunk_id: uuid.UUID | None = None
    incident_id: uuid.UUID | None = None
    user_email: str | None = None
    kind: str
    comment: str | None = None
    created_at: datetime


class KnowledgeFeedbackDocumentSummary(BaseModel):
    document_id: str
    title: str
    status: str
    useful: int = 0
    not_useful: int = 0
    outdated: int = 0
    incorrect: int = 0
    useful_rate: float | None = None
    flagged: int = 0


class KnowledgeFeedbackSummary(BaseModel):
    totals: dict = {}
    total: int = 0
    documents: list[KnowledgeFeedbackDocumentSummary] = []
    missing_queries: list[dict] = []
    recent: list[KnowledgeFeedbackRead] = []
    retrieval: dict = {}


class KnowledgeGapRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    gap_key: str
    gap_type: str
    service_id: uuid.UUID | None = None
    title: str
    description: str
    topic: str | None = None
    evidence: dict = {}
    priority: str
    status: str
    occurrences: int
    first_detected_at: datetime
    last_detected_at: datetime
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    resolution_note: str | None = None
    created_at: datetime
    updated_at: datetime


class KnowledgeGapUpdate(BaseModel):
    status: GapStatus | None = None
    priority: GapPriority | None = None
    resolution_note: str | None = Field(default=None, max_length=2000)


class KnowledgeGapScanResponse(BaseModel):
    detected: int
    created: int
    updated: int
    reopened: int
    unchanged: int
    by_type: dict = {}
    by_priority: dict = {}
    scanned_at: str


class KnowledgeGapListResponse(BaseModel):
    items: list[KnowledgeGapRead]
    total: int


class KnowledgeAuditRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None = None
    actor_email: str | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    details: dict = {}
    created_at: datetime


class KnowledgeEvaluationResponse(BaseModel):
    available: bool
    generated_at: str | None = None
    dataset: str | None = None
    metrics: dict = {}
    ablations: dict = {}
    latency: dict = {}
    per_query: list[dict] = []
    baseline: dict = {}
    regression: dict = {}
