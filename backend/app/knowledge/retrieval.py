"""Hybrid knowledge retrieval: lexical + semantic + keyword/entity with score breakdown."""

from __future__ import annotations

import math
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError
from app.knowledge.audit import can_view_document, is_admin
from app.knowledge.embeddings import decode_vector, get_embedding_provider, cosine_similarity
from app.knowledge.incident_context import build_incident_context
from app.knowledge.text import content_tokens, make_snippet, weighted_entities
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
    KnowledgeQuery,
)
from app.models.user import User

FTS_STOPWORD_RE = re.compile(r"[^a-z0-9]+")
MAX_CANDIDATES = 20000

SIGNAL_KEYS = ("lexical", "semantic", "keyword")


@dataclass
class RetrievalOutcome:
    references: list[dict]
    query_id: uuid.UUID | None
    degraded: list[str] = field(default_factory=list)
    mode: str = "hybrid"
    latency_ms: int = 0
    weights: dict = field(default_factory=dict)
    candidate_count: int = 0
    top_k: int = 6
    min_score: float = 0.15
    empty_reason: str | None = None


class KnowledgeRetriever:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings or get_settings()

    # ------------------------------------------------------------------ filters
    def _parse_filters(self, filters: dict | None, user: User | None) -> dict:
        filters = dict(filters or {})
        parsed: dict = {}
        if filters.get("service_id"):
            try:
                parsed["service_id"] = uuid.UUID(str(filters["service_id"]))
            except ValueError as exc:
                raise BadRequestError("Invalid service_id filter.") from exc
        source_types = filters.get("source_type") or filters.get("source_types")
        if source_types:
            if isinstance(source_types, str):
                source_types = [source_types]
            values = []
            for item in source_types:
                try:
                    values.append(KnowledgeSourceType(str(item)).value)
                except ValueError as exc:
                    raise BadRequestError(f"Unknown source_type filter '{item}'.") from exc
            parsed["source_types"] = values
        tags = filters.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        parsed["tags"] = [str(tag).strip().lower() for tag in tags if str(tag).strip()][:10]
        statuses = filters.get("status") or filters.get("statuses")
        if statuses:
            if isinstance(statuses, str):
                statuses = [statuses]
            values = []
            for item in statuses:
                try:
                    value = KnowledgeDocumentStatus(str(item)).value
                except ValueError as exc:
                    raise BadRequestError(f"Unknown status filter '{item}'.") from exc
                if value == KnowledgeDocumentStatus.archived.value and not is_admin(user):
                    continue
                values.append(value)
            parsed["statuses"] = values
        for key in ("date_from", "date_to"):
            if filters.get(key):
                try:
                    raw = str(filters[key])
                    parsed[key] = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise BadRequestError(f"Invalid {key}; use an ISO date or datetime.") from exc
        doc_ids = filters.get("document_ids") or []
        if doc_ids:
            ids = []
            for item in doc_ids:
                try:
                    ids.append(uuid.UUID(str(item)))
                except ValueError as exc:
                    raise BadRequestError("Invalid document id filter.") from exc
            parsed["document_ids"] = ids
        return parsed

    def _candidate_statement(self, filters: dict, user: User | None):
        stmt = (
            select(KnowledgeChunk, KnowledgeDocument, KnowledgeDocumentVersion)
            .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
            .join(KnowledgeDocumentVersion, KnowledgeChunk.version_id == KnowledgeDocumentVersion.id)
            .where(
                KnowledgeDocumentVersion.is_current.is_(True),
                KnowledgeDocument.ingestion_status == KnowledgeIngestionStatus.ready,
                KnowledgeDocumentVersion.ingestion_status == KnowledgeIngestionStatus.ready,
            )
        )
        statuses = filters.get("statuses")
        if statuses:
            stmt = stmt.where(KnowledgeDocument.status.in_(statuses))
        else:
            stmt = stmt.where(
                KnowledgeDocument.status.in_(
                    [KnowledgeDocumentStatus.active.value, KnowledgeDocumentStatus.needs_review.value]
                )
            )
        if not is_admin(user):
            from app.security.permissions import effective_role, role_aliases

            spellings = sorted(role_aliases(effective_role(user) if user is not None else None))
            stmt = stmt.where(
                or_(
                    KnowledgeDocument.access_level == KnowledgeAccessLevel.organization.value,
                    *[KnowledgeDocument.allowed_roles.contains([spelling]) for spelling in spellings],
                )
            )
        if filters.get("service_id"):
            stmt = stmt.where(
                KnowledgeDocument.id.in_(
                    select(KnowledgeDocumentService.document_id).where(
                        KnowledgeDocumentService.service_id == filters["service_id"]
                    )
                )
            )
        if filters.get("source_types"):
            stmt = stmt.where(KnowledgeDocument.source_type.in_(filters["source_types"]))
        for tag in filters.get("tags", []):
            stmt = stmt.where(KnowledgeDocument.tags.contains([tag]))
        if filters.get("date_from"):
            stmt = stmt.where(KnowledgeDocument.updated_at >= filters["date_from"])
        if filters.get("date_to"):
            stmt = stmt.where(KnowledgeDocument.updated_at <= filters["date_to"])
        if filters.get("document_ids"):
            stmt = stmt.where(KnowledgeDocument.id.in_(filters["document_ids"]))
        stmt = stmt.order_by(KnowledgeDocument.id, KnowledgeChunk.chunk_index)
        return stmt

    # ------------------------------------------------------------------ weights
    def _weights(self, requested: dict | None, mode: str) -> dict[str, float]:
        base = {
            "lexical": self.settings.knowledge_weight_lexical,
            "semantic": self.settings.knowledge_weight_semantic,
            "keyword": self.settings.knowledge_weight_keyword,
        }
        if requested:
            for key in SIGNAL_KEYS:
                if key in requested and requested[key] is not None:
                    try:
                        value = float(requested[key])
                    except (TypeError, ValueError) as exc:
                        raise BadRequestError(f"Weight '{key}' must be a number.") from exc
                    if value < 0 or value > 1:
                        raise BadRequestError(f"Weight '{key}' must be between 0 and 1.")
                    base[key] = value
        if mode != "hybrid":
            if mode not in SIGNAL_KEYS:
                raise BadRequestError("mode must be one of hybrid, lexical, semantic, keyword.")
            base = {key: (1.0 if key == mode else 0.0) for key in SIGNAL_KEYS}
        if sum(base.values()) <= 0:
            raise BadRequestError("At least one retrieval signal weight must be greater than 0.")
        return base

    # ------------------------------------------------------------------ lexical
    def _fts_query(self, query_text: str) -> str:
        tokens: list[str] = []
        for token in content_tokens(query_text):
            clean = FTS_STOPWORD_RE.sub("", token.lower())
            if len(clean) >= 2 and clean not in tokens:
                tokens.append(clean)
            if len(tokens) >= 30:
                break
        return " | ".join(tokens)

    # ------------------------------------------------------------------ main entry
    def search(
        self,
        query: str,
        *,
        user: User | None,
        top_k: int | None = None,
        min_score: float | None = None,
        filters: dict | None = None,
        weights: dict | None = None,
        mode: str = "hybrid",
        incident_id: uuid.UUID | None = None,
        investigation_id: uuid.UUID | None = None,
        extra_terms: list[str] | None = None,
        extra_service_ids: list[uuid.UUID] | None = None,
        persist: bool = True,
        snippet_chars: int = 600,
        content_chars: int = 1600,
    ) -> RetrievalOutcome:
        started = time.perf_counter()
        query = (query or "").strip()
        if not query:
            raise BadRequestError("A search query is required.")
        if len(query) > self.settings.knowledge_max_query_chars * 2:
            raise BadRequestError(
                f"The query is too long (maximum {self.settings.knowledge_max_query_chars * 2} characters)."
            )
        top_k = top_k or self.settings.knowledge_default_top_k
        if top_k < 1 or top_k > self.settings.knowledge_max_top_k:
            raise BadRequestError(f"top_k must be between 1 and {self.settings.knowledge_max_top_k}.")
        min_score = self.settings.knowledge_min_score if min_score is None else float(min_score)
        if min_score < 0 or min_score > 1:
            raise BadRequestError("min_score must be between 0 and 1.")
        mode = (mode or "hybrid").lower()
        base_weights = self._weights(weights, mode)
        parsed_filters = self._parse_filters(filters, user)
        degraded: list[str] = []

        fts_query = self._fts_query(query)
        tsquery = func.to_tsquery("english", fts_query) if fts_query else None
        base_stmt = self._candidate_statement(parsed_filters, user)
        rows: list = []
        lexical_raw: dict[uuid.UUID, float] = {}
        lexical_ok = False
        if tsquery is not None:
            try:
                with self.db.begin_nested():
                    lexical_expr = func.ts_rank_cd(KnowledgeChunk.lexical_vector, tsquery).label("lexical_raw")
                    result = self.db.execute(base_stmt.add_columns(lexical_expr))
                    for chunk, document, version, raw in result.all():
                        rows.append((chunk, document, version))
                        lexical_raw[chunk.id] = float(raw or 0.0)
                lexical_ok = True
            except SQLAlchemyError:
                rows = []
                lexical_raw = {}
                degraded.append("lexical_fallback")
        else:
            degraded.append("lexical_fallback")
        if not rows:
            try:
                with self.db.begin_nested():
                    rows = [tuple(row) for row in self.db.execute(base_stmt).all()]
            except SQLAlchemyError as exc:
                raise BadRequestError("Knowledge candidates could not be loaded from the database.") from exc
        if len(rows) > MAX_CANDIDATES:
            rows = rows[:MAX_CANDIDATES]

        if not rows:
            outcome = RetrievalOutcome(
                references=[],
                query_id=None,
                degraded=degraded,
                mode=mode,
                latency_ms=int((time.perf_counter() - started) * 1000),
                weights=base_weights,
                candidate_count=0,
                top_k=top_k,
                min_score=min_score,
                empty_reason="no_accessible_documents",
            )
            if persist:
                outcome.query_id = self._persist_query(query, user, parsed_filters, base_weights, outcome, incident_id, investigation_id)
            return outcome

        # Query embedding
        query_vector: list[float] | None = None
        semantic_provider_ok = False
        if base_weights.get("semantic", 0) > 0 or mode == "semantic":
            try:
                provider = get_embedding_provider(self.settings)
                query_vector = provider.embed([query[:4000]])[0]
                semantic_provider_ok = True
            except Exception:  # noqa: BLE001 - any provider failure degrades semantic only
                degraded.append("semantic_unavailable")
                query_vector = None
        if mode == "semantic" and query_vector is None:
            degraded.append("semantic_unavailable")

        query_entities = weighted_entities(query, extra_terms)
        total_entity_weight = sum(query_entities.values()) or 1.0
        query_token_set = set(content_tokens(query))
        effective_weights = dict(base_weights)
        if query_vector is None:
            effective_weights["semantic"] = 0.0
        if not lexical_ok and effective_weights.get("lexical", 0) > 0:
            # Python lexical fallback still contributes under the lexical weight.
            pass
        weight_total = sum(effective_weights.values()) or 1.0

        # Feedback + tag lookup for trust/rerank
        doc_ids = {document.id for _, document, _ in rows}
        feedback = self._feedback_counts(doc_ids)
        service_links = self._doc_services(doc_ids)
        wanted_services = set(extra_service_ids or [])
        if parsed_filters.get("service_id"):
            wanted_services.add(parsed_filters["service_id"])
        filter_tags = set(parsed_filters.get("tags", []))
        now = datetime.now(timezone.utc)

        scored: list[dict] = []
        for chunk, document, version in rows:
            title_heading = f"{document.title} {chunk.heading_path}".lower()
            haystack = f"{document.title}\n{chunk.heading_path}\n{' '.join(document.tags or [])}\n{chunk.content}".lower()
            matched_terms = [term for term in query_entities if term in haystack]
            keyword_raw = sum(query_entities[term] for term in matched_terms) / total_entity_weight
            keyword_score = max(0.0, min(1.0, keyword_raw))

            if lexical_ok:
                raw = lexical_raw.get(chunk.id, 0.0)
                lexical_score = raw / (raw + 1.0) if raw > 0 else 0.0
            else:
                chunk_tokens = set(content_tokens(chunk.content + " " + chunk.heading_path))
                if query_token_set:
                    lexical_score = len(query_token_set & chunk_tokens) / len(query_token_set)
                else:
                    lexical_score = 0.0
                lexical_score = max(0.0, min(1.0, lexical_score))

            semantic_score = 0.0
            if query_vector is not None and chunk.embedding:
                chunk_vector = decode_vector(chunk.embedding)
                semantic_score = max(0.0, min(1.0, cosine_similarity(query_vector, chunk_vector)))
            elif base_weights.get("semantic", 0) > 0 and not semantic_provider_ok and "semantic_unavailable" not in degraded:
                degraded.append("semantic_unavailable")

            combined = (
                effective_weights["lexical"] * lexical_score
                + effective_weights["semantic"] * semantic_score
                + effective_weights["keyword"] * keyword_score
            ) / weight_total

            # Rerank boosts
            heading_matched = [term for term in matched_terms if term in title_heading]
            heading_boost = min(0.08, 0.08 * len(heading_matched) / max(1, min(len(query_entities), 6)))
            service_boost = 0.0
            doc_service_ids = service_links.get(document.id, set())
            if wanted_services and doc_service_ids & wanted_services:
                service_boost = 0.05
            elif extra_terms and any(term.lower() in f"{document.title} {' '.join(document.tags or [])}".lower() for term in extra_terms[:6] if len(term) >= 3):
                service_boost = 0.03
            tag_boost = 0.04 if filter_tags and (set(document.tags or []) & filter_tags) else 0.0
            boost = min(0.15, heading_boost + service_boost + tag_boost)

            # Trust multiplier
            trust = 1.0
            trust_reasons: list[str] = []
            if document.status == KnowledgeDocumentStatus.needs_review:
                trust *= 0.85
                trust_reasons.append("needs_review")
            counts = feedback.get(document.id, {})
            useful = counts.get("useful", 0)
            flagged = counts.get("outdated", 0) + counts.get("incorrect", 0)
            not_useful = counts.get("not_useful", 0)
            if flagged > 0:
                trust *= 0.75
                trust_reasons.append("flagged_by_feedback")
            elif not_useful > useful:
                trust *= 0.90
                trust_reasons.append("mostly_not_useful")
            if useful > 0 and useful >= flagged and useful >= not_useful:
                trust = min(1.05, trust * 1.05)
                trust_reasons.append("positive_feedback")
            review_date = document.last_reviewed_at or document.created_at
            if review_date is not None:
                if review_date.tzinfo is None:
                    review_date = review_date.replace(tzinfo=timezone.utc)
                age_days = (now - review_date).days
                if age_days > self.settings.knowledge_stale_days:
                    trust *= 0.95
                    trust_reasons.append("stale_review")
            final = max(0.0, min(1.0, (combined + boost) * trust))
            if final < min_score:
                continue

            reason_bits: list[str] = []
            if lexical_score > 0:
                reason_bits.append(f"lexical match ({lexical_score:.2f})")
            if semantic_score > 0:
                reason_bits.append(f"semantic similarity ({semantic_score:.2f})")
            if matched_terms:
                reason_bits.append("keyword: " + ", ".join(matched_terms[:6]))
            if heading_boost:
                reason_bits.append("matches title/heading")
            if service_boost:
                reason_bits.append("matches affected service")
            scored.append(
                {
                    "chunk": chunk,
                    "document": document,
                    "version": version,
                    "lexical": lexical_score,
                    "semantic": semantic_score,
                    "keyword": keyword_score,
                    "combined": combined,
                    "boost": boost,
                    "trust": trust,
                    "trust_reasons": trust_reasons,
                    "final": final,
                    "matched_terms": matched_terms,
                    "reason": "; ".join(reason_bits) or "weak match",
                }
            )

        scored.sort(key=lambda item: (-item["final"], item["document"].title, item["chunk"].chunk_index))
        total_above = len(scored)
        selected = scored[:top_k]
        retrieved_at = datetime.now(timezone.utc).isoformat()
        references: list[dict] = []
        for index, item in enumerate(selected, start=1):
            chunk = item["chunk"]
            document = item["document"]
            version = item["version"]
            snippet_terms = item["matched_terms"] or list(query_entities.keys())[:8]
            content = chunk.content
            references.append(
                {
                    "reference": f"K{index}",
                    "document_id": str(document.id),
                    "document_title": document.title,
                    "source_type": getattr(document.source_type, "value", str(document.source_type)),
                    "source_ref": document.source_ref,
                    "version": version.version,
                    "document_status": getattr(document.status, "value", str(document.status)),
                    "chunk_id": str(chunk.id),
                    "chunk_index": chunk.chunk_index,
                    "heading_path": chunk.heading_path,
                    "section_title": chunk.section_title,
                    "page_number": chunk.page_number,
                    "snippet": make_snippet(content, snippet_terms, snippet_chars),
                    "content": content[:content_chars],
                    "score": round(item["final"], 4),
                    "breakdown": {
                        "lexical": round(item["lexical"], 4),
                        "semantic": round(item["semantic"], 4),
                        "keyword": round(item["keyword"], 4),
                        "combined": round(item["combined"], 4),
                        "rerank_boost": round(item["boost"], 4),
                        "trust_multiplier": round(item["trust"], 4),
                        "final": round(item["final"], 4),
                    },
                    "weights": {key: round(value / weight_total, 4) for key, value in effective_weights.items()},
                    "matched_terms": item["matched_terms"][:12],
                    "trust_reasons": item["trust_reasons"],
                    "reason": item["reason"],
                    "retrieved_at": retrieved_at,
                }
            )

        outcome = RetrievalOutcome(
            references=references,
            query_id=None,
            degraded=degraded,
            mode=mode,
            latency_ms=int((time.perf_counter() - started) * 1000),
            weights={key: round(value / weight_total, 4) for key, value in effective_weights.items()},
            candidate_count=len(rows),
            top_k=top_k,
            min_score=min_score,
            empty_reason=None if references else ("no_results_above_threshold" if total_above == 0 else None),
        )
        if persist:
            outcome.query_id = self._persist_query(query, user, parsed_filters, effective_weights, outcome, incident_id, investigation_id)
        return outcome

    # ------------------------------------------------------------------ helpers
    def _feedback_counts(self, doc_ids: set[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
        if not doc_ids:
            return {}
        from app.models.knowledge import KnowledgeFeedback

        rows = self.db.execute(
            select(KnowledgeFeedback.document_id, KnowledgeFeedback.kind, func.count())
            .where(KnowledgeFeedback.document_id.in_(doc_ids))
            .group_by(KnowledgeFeedback.document_id, KnowledgeFeedback.kind)
        ).all()
        result: dict[uuid.UUID, dict[str, int]] = {}
        for document_id, kind, count in rows:
            result.setdefault(document_id, {})[getattr(kind, "value", str(kind))] = int(count)
        return result

    def _doc_services(self, doc_ids: set[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
        if not doc_ids:
            return {}
        rows = self.db.execute(
            select(KnowledgeDocumentService.document_id, KnowledgeDocumentService.service_id).where(
                KnowledgeDocumentService.document_id.in_(doc_ids)
            )
        ).all()
        result: dict[uuid.UUID, set[uuid.UUID]] = {}
        for document_id, service_id in rows:
            result.setdefault(document_id, set()).add(service_id)
        return result

    def _persist_query(
        self,
        query_text: str,
        user: User | None,
        filters: dict,
        weights: dict,
        outcome: RetrievalOutcome,
        incident_id: uuid.UUID | None,
        investigation_id: uuid.UUID | None,
    ) -> uuid.UUID:
        safe_filters = {
            key: ([str(value) for value in val] if isinstance(val, list) else (val.isoformat() if isinstance(val, (datetime, date)) else str(val)))
            for key, val in filters.items()
            if val not in (None, [], "")
        }
        record = KnowledgeQuery(
            query_text=query_text[:4000],
            normalized_query=" ".join(content_tokens(query_text))[:1000],
            user_id=user.id if user is not None else None,
            incident_id=incident_id,
            investigation_id=investigation_id,
            filters=safe_filters,
            weights=weights,
            top_k=outcome.top_k,
            min_score=outcome.min_score,
            mode=outcome.mode,
            results=outcome.references,
            result_count=len(outcome.references),
            latency_ms=outcome.latency_ms,
            degraded=outcome.degraded,
        )
        self.db.add(record)
        self.db.flush()
        return record.id

    def search_for_incident(
        self,
        incident,
        analysis=None,
        *,
        user: User | None,
        top_k: int | None = None,
        min_score: float | None = None,
        persist: bool = True,
        investigation_id: uuid.UUID | None = None,
        filters: dict | None = None,
    ) -> RetrievalOutcome:
        context = build_incident_context(self.db, incident, analysis)
        merged_filters = dict(filters or {})
        return self.search(
            context.query_text,
            user=user,
            top_k=top_k,
            min_score=min_score,
            filters=merged_filters,
            incident_id=incident.id,
            investigation_id=investigation_id,
            extra_terms=context.terms,
            extra_service_ids=context.service_ids,
            persist=persist,
        )

    # ------------------------------------------------------------------ access checks
    def get_accessible_document(self, document_id: uuid.UUID, user: User | None) -> KnowledgeDocument | None:
        document = self.db.get(KnowledgeDocument, document_id)
        if document is None or not can_view_document(document, user):
            return None
        return document


def validate_citations(citations: list[dict], references: list[dict]) -> tuple[list[dict], list[str]]:
    """Keep only citations whose reference id resolves to a retrieved reference."""
    by_reference = {ref["reference"]: ref for ref in references}
    valid: list[dict] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for citation in citations or []:
        reference = str(citation.get("reference", "")).strip().upper()
        if reference not in by_reference:
            if reference:
                invalid.append(reference)
            continue
        if reference in seen:
            continue
        seen.add(reference)
        source = by_reference[reference]
        valid.append(
            {
                "reference": reference,
                "document_id": source["document_id"],
                "document_title": source["document_title"],
                "chunk_id": source["chunk_id"],
                "heading_path": source.get("heading_path") or "",
                "section_title": source.get("section_title"),
                "usage": str(citation.get("usage", "")).strip()[:600],
            }
        )
    return valid, sorted(set(invalid))


def log_safe(value: object, limit: int = 200) -> str:
    text = " ".join(str(value).split())
    return text[:limit] if len(text) > limit else text


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return ordered[rank]
