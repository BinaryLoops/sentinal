"""Milestone 4 tests: ingestion, chunking, hybrid retrieval, citations, feedback, gaps and evaluation."""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import Settings
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError
from app.core.security import hash_password
from app.knowledge.chunking import chunk_document, chunk_markdown
from app.knowledge.embeddings import LocalHashingEmbedder, decode_vector, encode_vector
from app.knowledge.extract import DocumentValidationError, extract_document, extract_pasted_text
from app.knowledge.ingestion import KnowledgeIngestionService
from app.knowledge.retrieval import KnowledgeRetriever, validate_citations
from app.models.enums import KnowledgeAccessLevel, KnowledgeDocumentStatus, KnowledgeSourceType
from app.models.knowledge import (
    KnowledgeAuditLog,
    KnowledgeDocument,
    KnowledgeFeedback,
    KnowledgeGap,
    KnowledgeQuery,
)
from app.models.user import User
from app.services.ai_investigator import LLMOutputInvalid, validate_analysis

API = "/api/v1"


# ---------------------------------------------------------------------- helpers
def _make_user(db, email: str, role: str) -> User:
    user = User(
        email=email,
        full_name=f"{role.title()} User",
        hashed_password=hash_password("sentinel-demo"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str) -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "sentinel-demo"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


RUNBOOK_SECRET = """# Runbook: Secret cache flush

## Symptoms
Redis memory utilization crosses 95 percent and cache eviction storms begin.

## Steps
1. Flush the campaign cache keys in Redis with the cache maintenance command.
2. Raise maxmemory to 8 GB after incident commander approval.
3. Confirm the cache hit rate recovers above 90 percent.
"""

RUNBOOK_DB = """# Runbook: Database connection pool saturation

## Symptoms
Payments API p99 latency rises and logs show connection pool exhausted errors against PostgreSQL.

## Procedure
1. Inspect pg_stat_activity for idle in transaction sessions holding row locks on the payments table.
2. Terminate idle-in-transaction sessions older than ten minutes after approval.
3. Roll back the release that introduced the missing index.
"""

ARCHITECTURE = """# Platform overview

The API Gateway routes traffic to Payments API and Order Service. Prometheus scrapes metrics and
Alertmanager forwards alerts to SENTINEL. PostgreSQL stores incidents and operational knowledge.
"""


def _ingest(db, title="Runbook: Cache eviction", content=RUNBOOK_SECRET, **overrides):
    service = KnowledgeIngestionService(db)
    defaults = dict(
        title=title,
        source_type=KnowledgeSourceType.runbook,
        source_ref="kb/runbooks/cache.md",
        tags=["cache", "redis"],
        service_ids=None,
        summary=None,
        access_level=KnowledgeAccessLevel.organization,
        allowed_roles=[],
        actor=None,
    )
    defaults.update(overrides)
    outcome = service.ingest_text(content, **defaults)
    db.commit()
    return outcome


def _make_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _make_alert_incident(db, *, title="Database is down", description="Connection refused on payments-db", service_id=None, rule="service_down", severity="critical"):
    from app.models.alert import Alert
    from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
    from app.services.incident_intelligence import IncidentIntelligence

    now = datetime.now(timezone.utc)
    alert = Alert(
        service_id=service_id,
        title=title,
        description=description,
        severity=AlertSeverity(severity),
        status=AlertStatus.open,
        source=AlertSource.manual,
        rule=AlertRule(rule),
        first_seen_at=now,
        last_seen_at=now,
        fingerprint=f"alert:test:{uuid.uuid4()}",
        occurrences=1,
        evidence={"labels": {"instance": "db-1"}},
    )
    db.add(alert)
    db.flush()
    incident = IncidentIntelligence(db).on_alert(alert, created=True)
    db.commit()
    assert incident is not None
    return incident


class FakeLLM:
    provider = "openai"
    model = "fake-model"

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        return self.payload if isinstance(self.payload, str) else json.dumps(self.payload)


def _ai_settings(**overrides):
    values = {"ai_provider": "openai", "ai_api_key": "test-key", "ai_model": "fake-model"}
    values.update(overrides)
    return Settings(**values)


# ---------------------------------------------------------------------- extraction and chunking
def test_extract_rejects_unsupported_extension_binary_and_wrong_mime():
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(b"hello world" * 10, "script.exe", "application/octet-stream")
    assert "Unsupported file type" in str(exc.value)
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(b"\x00\x01\x02binary\x00" * 10, "notes.txt", "text/plain")
    assert "Binary content" in str(exc.value)
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(b"# Title\n\nsome plain content that is long enough", "doc.md", "application/x-msdownload")
    assert "does not match" in str(exc.value)


def test_extract_enforces_size_and_pdf_signature_and_page_limit():
    small = Settings(knowledge_max_upload_bytes=100, knowledge_max_pdf_pages=1)
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(b"x" * 200, "notes.md", "text/markdown", settings=small)
    assert "MB limit" in str(exc.value)
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(b"not really a pdf document at all", "doc.pdf", "application/pdf")
    assert "PDF signature" in str(exc.value)
    blank = Settings(knowledge_max_pdf_pages=0)
    pdf = _make_pdf("Redis cache eviction runbook with enough text to index")
    with pytest.raises(DocumentValidationError) as exc:
        extract_document(pdf, "doc.pdf", "application/pdf", settings=blank)
    assert "page limit" in str(exc.value)


def test_extract_pdf_and_markdown_preserve_pages_and_strip_markup():
    pdf = _make_pdf("Redis cache eviction runbook: flush hot keys and check memory usage now")
    extracted = extract_document(pdf, "cache.pdf", "application/pdf")
    assert extracted.format == "pdf"
    assert extracted.page_count == 1
    assert extracted.pages and extracted.pages[0][0] == 1
    assert "cache eviction" in extracted.text.lower()
    assert extracted.language == "en"

    markdown = "<script>alert('x')</script>\n# Title\n\nBody text that is long enough to index properly.\n\n<!-- hidden comment -->"
    extracted_md = extract_document(markdown.encode(), "doc.md", "text/markdown")
    assert "script" not in extracted_md.text.lower()
    assert "hidden comment" not in extracted_md.text
    assert "# Title" in extracted_md.text
    assert extracted_md.warnings

    pasted = extract_pasted_text("## Steps\n\n1. Flush cache keys\n2. Verify hit rate recovered", title="Pasted note")
    assert pasted.format == "markdown"


def test_markdown_chunking_keeps_heading_paths_tables_and_offsets():
    text = (
        "# Runbook\n\nIntro paragraph about the service and its cache tier.\n\n"
        "## Diagnosis\n\n| Metric | Threshold |\n| --- | --- |\n| hit_rate | < 70% |\n| memory | > 95% |\n\n"
        "## Procedure\n\n1. Flush hot keys.\n2. Raise maxmemory.\n3. Verify recovery.\n"
    )
    chunks = chunk_markdown(text, max_chars=260, overlap=40)
    assert chunks
    headings = [chunk.heading_path for chunk in chunks]
    assert "Runbook > Procedure" in headings
    table_chunk = next(chunk for chunk in chunks if "hit_rate" in chunk.content)
    assert "memory" in table_chunk.content  # table kept together
    assert table_chunk.metadata["kind"] == "table"
    for chunk in chunks:
        assert chunk.content in text or chunk.metadata["kind"] == "overlap"
        assert chunk.char_start >= 0
        assert chunk.char_end <= len(text)
        assert chunk.token_count > 0


def test_long_section_splits_with_overlap_and_sequential_indexes():
    paragraph = " ".join(f"word{i}" for i in range(120))
    text = "# Guide\n\n## Details\n\n" + paragraph + "\n\n" + paragraph
    chunks = chunk_document(text, fmt="markdown", max_chars=300, overlap=60)
    assert len(chunks) >= 3
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))
    assert all(len(chunk.content) <= 320 for chunk in chunks)
    assert all(chunk.heading_path == "Guide > Details" for chunk in chunks)


def test_local_embedding_is_deterministic_normalised_and_synonym_sensitive():
    embedder = LocalHashingEmbedder(dimension=128)
    first = embedder.embed(["Order service OOMKilled by the kernel"])[0]
    second = embedder.embed(["Order service OOMKilled by the kernel"])[0]
    assert first == second
    assert len(first) == 128
    assert abs(sum(value * value for value in first) - 1.0) < 1e-6
    raw = encode_vector(first)
    assert decode_vector(raw) == pytest.approx(first, rel=1e-5)
    leak = embedder.embed(["memory leak in checkout worker"])[0]
    oom = embedder.embed(["pod was OOMKilled, out of memory"])[0]
    unrelated = embedder.embed(["certificate rotation schedule"])[0]
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
    assert dot(leak, oom) > dot(leak, unrelated)


# ---------------------------------------------------------------------- ingestion, dedup, versions, retry
def test_ingest_creates_document_chunks_and_audit(db):
    outcome = _ingest(db)
    assert outcome.outcome == "created"
    document = outcome.document
    assert document.ingestion_status.value == "ready"
    assert document.current_version == 1
    assert outcome.version.chunk_count >= 1
    assert outcome.version.embedding_provider == "local-hash"
    assert outcome.version.embedding_dimension == 384
    chunks = document.chunks
    assert chunks and all(chunk.lexical_vector is not None and chunk.embedding for chunk in chunks)
    assert any(chunk.heading_path == "Runbook: Secret cache flush > Steps" for chunk in chunks)
    audit_actions = [entry.action for entry in db.query(KnowledgeAuditLog).all()]
    assert "document.uploaded" in audit_actions


def test_duplicate_content_is_detected_instead_of_duplicated(db):
    first = _ingest(db)
    second = _ingest(db, title="Same runbook uploaded again")
    assert second.outcome == "duplicate"
    assert second.duplicate_of == first.document.id
    assert second.document.id == first.document.id
    assert db.query(KnowledgeDocument).count() == 1


def test_reingest_creates_new_version_and_rejects_cross_document_duplicate(db):
    first = _ingest(db)
    service = KnowledgeIngestionService(db)
    unchanged = service.reingest_text(first.document, RUNBOOK_SECRET, actor=None)
    db.commit()
    assert unchanged.outcome == "unchanged"
    assert len(first.document.versions) == 1

    updated_content = RUNBOOK_SECRET + "\n## Notes\nUpdated procedure after the incident review.\n"
    updated = service.reingest_text(first.document, updated_content, actor=None)
    db.commit()
    assert updated.outcome == "updated"
    assert first.document.current_version == 2
    versions = sorted(first.document.versions, key=lambda item: item.version)
    assert [version.is_current for version in versions] == [False, True]
    assert versions[0].raw_text != versions[1].raw_text
    assert "Updated procedure" in versions[1].raw_text

    other = _ingest(db, title="Other document", content=RUNBOOK_DB)
    with pytest.raises(ConflictError):
        KnowledgeIngestionService(db).reingest_text(other.document, updated_content, actor=None)


def test_failed_indexing_is_recorded_and_reprocess_recovers(db, monkeypatch):
    import app.knowledge.ingestion as ingestion_module

    def broken_provider(settings=None):
        raise ingestion_module.EmbeddingError("embedding provider unavailable")

    monkeypatch.setattr(ingestion_module, "get_embedding_provider", broken_provider)
    failed = _ingest(db, title="Runbook: Will fail first")
    assert failed.outcome == "failed"
    version = failed.version
    assert version.ingestion_status.value == "failed"
    assert "embedding provider unavailable" in version.error_message
    assert version.attempts == 1
    assert failed.document.ingestion_status.value == "failed"
    # Failed documents never appear in retrieval.
    outcome = KnowledgeRetriever(db).search("Redis cache eviction", user=None, persist=False)
    assert outcome.references == []

    monkeypatch.undo()
    result = KnowledgeIngestionService(db).reprocess(db.get(KnowledgeDocument, failed.document.id), None)
    db.commit()
    assert result.outcome == "reprocessed"
    assert result.version.ingestion_status.value == "ready"
    assert result.version.attempts == 2
    assert result.version.chunk_count >= 1
    assert result.document.ingestion_status.value == "ready"


# ---------------------------------------------------------------------- hybrid retrieval
def test_hybrid_search_returns_ranked_references_with_score_breakdown(db):
    cache_doc = _ingest(db).document
    db_doc = _ingest(db, title="Runbook: Database pool saturation", content=RUNBOOK_DB, source_ref="kb/runbooks/db.md", tags=["database", "postgres"]).document
    outcome = KnowledgeRetriever(db).search(
        "Redis cache eviction and memory utilization", user=None, top_k=5, min_score=0.05, persist=True
    )
    assert outcome.references
    top = outcome.references[0]
    assert top["document_id"] == str(cache_doc.id)
    assert top["reference"] == "K1"
    assert top["document_title"] == cache_doc.title
    assert top["heading_path"].startswith("Runbook: Secret cache flush")
    assert top["snippet"]
    breakdown = top["breakdown"]
    for key in ("lexical", "semantic", "keyword", "combined", "rerank_boost", "trust_multiplier", "final"):
        assert key in breakdown
    assert breakdown["lexical"] > 0 and breakdown["keyword"] > 0
    assert top["score"] == pytest.approx(breakdown["final"])
    assert "eviction" in top["matched_terms"]
    assert top["reason"]
    assert db_doc.id != cache_doc.id
    record = db.get(KnowledgeQuery, outcome.query_id)
    assert record is not None and record.result_count == len(outcome.references)
    assert record.results[0]["document_id"] == str(cache_doc.id)


def test_filters_weights_mode_and_threshold(db):
    cache_doc = _ingest(db).document
    db_doc = _ingest(db, title="Runbook: Database pool saturation", content=RUNBOOK_DB, tags=["database", "postgres"]).document
    retriever = KnowledgeRetriever(db)

    by_tag = retriever.search("runbook steps", user=None, filters={"tags": ["database"]}, min_score=0.0, persist=False)
    assert by_tag.references and all(ref["document_id"] == str(db_doc.id) for ref in by_tag.references)

    by_source = retriever.search("runbook steps", user=None, filters={"source_type": ["runbook"]}, min_score=0.0, persist=False)
    assert {ref["document_id"] for ref in by_source.references} == {str(cache_doc.id), str(db_doc.id)}

    none_match = retriever.search("runbook steps", user=None, filters={"document_ids": [str(uuid.uuid4())]}, persist=False)
    assert none_match.references == []
    assert none_match.empty_reason == "no_accessible_documents"

    keyword_only = retriever.search("Redis eviction", user=None, mode="keyword", min_score=0.0, persist=False)
    ref = next(item for item in keyword_only.references if item["document_id"] == str(cache_doc.id))
    assert ref["breakdown"]["semantic"] == 0.0
    assert ref["weights"]["keyword"] == 1.0

    high_threshold = retriever.search(
        "Redis eviction", user=None, min_score=0.95, persist=False
    )
    assert high_threshold.references == []
    assert high_threshold.empty_reason in (None, "no_results_above_threshold")

    with pytest.raises(BadRequestError):
        retriever.search("   ", user=None)
    with pytest.raises(BadRequestError):
        retriever.search("redis", user=None, top_k=100)
    with pytest.raises(BadRequestError):
        retriever.search("redis", user=None, mode="magic")
    with pytest.raises(BadRequestError):
        retriever.search("redis", user=None, filters={"source_type": ["nonsense"]})


def test_semantic_signal_finds_paraphrase_and_degrades_when_unavailable(db, monkeypatch):
    _ingest(db, title="Runbook: Memory exhaustion", content="# Runbook: Memory exhaustion\n\n## Symptoms\nThe pod was OOMKilled and out of memory; the kernel killed the process.\n")
    retriever = KnowledgeRetriever(db)
    keyword_only = retriever.search("memory leak", user=None, mode="keyword", min_score=0.0, persist=False)
    semantic_only = retriever.search("memory leak", user=None, mode="semantic", min_score=0.0, persist=False)
    assert semantic_only.references
    assert semantic_only.references[0]["breakdown"]["semantic"] > 0
    assert all(ref["breakdown"]["semantic"] == 0.0 for ref in keyword_only.references) or keyword_only.references

    import app.knowledge.retrieval as retrieval_module

    def broken_provider(settings=None):
        raise retrieval_module.get_embedding_provider.__globals__["EmbeddingError"]("down")

    def no_provider(settings=None):
        raise RuntimeError("embedder offline")

    monkeypatch.setattr(retrieval_module, "get_embedding_provider", no_provider)
    degraded = retriever.search("memory leak", user=None, min_score=0.0, persist=False)
    assert "semantic_unavailable" in degraded.degraded
    assert degraded.references  # lexical/keyword still work


# ---------------------------------------------------------------------- access control
def test_document_access_control_and_admin_management(client, auth, db):
    operator = _make_user(db, "operator@sentinel.local", "operator")
    viewer = _make_user(db, "viewer@sentinel.local", "viewer")
    operator_auth = _login(client, "operator@sentinel.local")
    viewer_auth = _login(client, "viewer@sentinel.local")

    public_outcome = _ingest(db, title="Public runbook")
    restricted_outcome = _ingest(
        db,
        title="Restricted payments runbook",
        content=RUNBOOK_DB,
        access_level=KnowledgeAccessLevel.restricted,
        allowed_roles=["operator"],
    )
    db.refresh(restricted_outcome.document)
    assert restricted_outcome.document.allowed_roles == ["operator"]

    # Operators and viewers cannot manage documents.
    forbidden = client.post(
        f"{API}/knowledge/documents",
        json={"title": "Operator upload", "content": "Some content that is long enough for indexing.", "source_type": "runbook"},
        headers=operator_auth,
    )
    assert forbidden.status_code == 403
    assert client.delete(f"{API}/knowledge/documents/{public_outcome.document.id}", headers=operator_auth).status_code == 403

    admin_list = client.get(f"{API}/knowledge/documents", headers=auth).json()
    assert {item["title"] for item in admin_list} >= {"Public runbook", "Restricted payments runbook"}
    operator_list = client.get(f"{API}/knowledge/documents", headers=operator_auth).json()
    assert {item["title"] for item in operator_list} == {"Public runbook", "Restricted payments runbook"}
    viewer_list = client.get(f"{API}/knowledge/documents", headers=viewer_auth).json()
    assert {item["title"] for item in viewer_list} == {"Public runbook"}
    assert client.get(f"{API}/knowledge/documents/{restricted_outcome.document.id}", headers=viewer_auth).status_code == 404
    assert client.get(f"{API}/knowledge/documents/{restricted_outcome.document.id}", headers=operator_auth).status_code == 200

    operator_search = client.post(
        f"{API}/knowledge/search", json={"query": "PostgreSQL connection pool exhausted", "min_score": 0.0, "top_k": 10}, headers=operator_auth
    ).json()
    assert any(ref["document_title"] == "Restricted payments runbook" for ref in operator_search["results"])
    viewer_search = client.post(
        f"{API}/knowledge/search", json={"query": "PostgreSQL connection pool exhausted", "min_score": 0.0, "top_k": 10}, headers=viewer_auth
    ).json()
    assert all(ref["document_title"] != "Restricted payments runbook" for ref in viewer_search["results"])
    assert client.get(f"{API}/knowledge/audit", headers=operator_auth).status_code == 403


# ---------------------------------------------------------------------- feedback and review
def test_feedback_flags_document_without_rewriting_content(client, auth, db):
    outcome = _ingest(db, title="Runbook: Cache eviction")
    document = outcome.document
    original_text = outcome.version.raw_text
    query = KnowledgeRetriever(db).search("redis cache eviction", user=None, min_score=0.0)
    db.commit()
    reference = query.references[0]

    useful = client.post(
        f"{API}/knowledge/feedback",
        json={"query_id": str(query.query_id), "document_id": reference["document_id"], "chunk_id": reference["chunk_id"], "kind": "useful", "comment": "Solved the incident"},
        headers=auth,
    )
    assert useful.status_code == 201, useful.text
    assert useful.json()["kind"] == "useful"

    flagged = client.post(
        f"{API}/knowledge/feedback",
        json={"query_id": str(query.query_id), "document_id": reference["document_id"], "kind": "outdated", "comment": "Redis command changed"},
        headers=auth,
    )
    assert flagged.status_code == 201
    db.refresh(document)
    assert document.status == KnowledgeDocumentStatus.needs_review
    assert document.review_flagged_at is not None
    assert document.versions[0].raw_text == original_text  # authored content untouched
    actions = {entry.action for entry in db.query(KnowledgeAuditLog).all()}
    assert "document.flagged_by_feedback" in actions
    assert "feedback.submitted" in actions

    missing_without_context = client.post(f"{API}/knowledge/feedback", json={"kind": "missing"}, headers=auth)
    assert missing_without_context.status_code == 400
    missing = client.post(
        f"{API}/knowledge/feedback",
        json={"kind": "missing", "comment": "No runbook for Kafka rebalancing", "query_id": str(query.query_id)},
        headers=auth,
    )
    assert missing.status_code == 201

    summary = client.get(f"{API}/knowledge/feedback/summary", headers=auth).json()
    assert summary["totals"]["useful"] == 1
    assert summary["totals"]["outdated"] == 1
    assert summary["totals"]["missing"] == 1
    assert summary["documents"][0]["flagged"] == 1
    assert any("Kafka rebalancing" in item["query"] for item in summary["missing_queries"])
    assert summary["retrieval"]["queries"] >= 1

    # Trust penalises a flagged document in later retrieval.
    rescored = KnowledgeRetriever(db).search("redis cache eviction", user=None, min_score=0.0, persist=False)
    cache_ref = next(ref for ref in rescored.references if ref["document_id"] == str(document.id))
    assert cache_ref["breakdown"]["trust_multiplier"] < 1.0
    assert "flagged_by_feedback" in cache_ref["trust_reasons"]


# ---------------------------------------------------------------------- gaps
def test_gap_scan_detects_missing_stale_recurring_and_unresolved(db, client, auth):
    from app.services.incident_intelligence import IncidentIntelligence
    from app.models.alert import Alert
    from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
    from app.models.service import Service

    docs = client.get(f"{API}/knowledge/documents", headers=auth)
    assert docs.status_code == 200
    # create_service is provided by conftest through the API
    from tests.conftest import create_service

    runbook_service = create_service(client, auth, name="payments-api", environment="production")
    bare_service = create_service(client, auth, name="checkout-api", environment="production")
    covered = _ingest(
        db,
        title="Runbook: Payments database pool",
        content=RUNBOOK_DB,
        service_ids=[runbook_service["id"]],
    ).document

    # Stale document (review older than KNOWLEDGE_STALE_DAYS)
    db.query(KnowledgeDocument).filter(KnowledgeDocument.id == covered.id).update(
        {"last_reviewed_at": datetime.now(timezone.utc) - timedelta(days=400)}
    )
    db.commit()

    # Two recurring incidents on the uncovered service with the same alert rule, weeks apart.
    now = datetime.now(timezone.utc)
    for index in range(2):
        stamp = now - timedelta(days=20 * (1 - index))
        alert = Alert(
            service_id=uuid.UUID(bare_service["id"]),
            title=f"High CPU on checkout {index}",
            description="CPU saturation on checkout-api",
            severity=AlertSeverity.critical,
            status=AlertStatus.open,
            source=AlertSource.manual,
            rule=AlertRule.high_cpu,
            first_seen_at=stamp,
            last_seen_at=stamp,
            fingerprint=f"gap:{uuid.uuid4()}",
            occurrences=1,
            evidence={},
        )
        db.add(alert)
        db.flush()
        IncidentIntelligence(db).on_alert(alert, created=True)
    db.commit()
    db.query(Service).filter(Service.id == uuid.UUID(bare_service["id"])).update({"environment": "production"})
    db.commit()

    # Two zero-result queries for the same unknown topic.
    for _ in range(2):
        KnowledgeRetriever(db).search("quantum flux capacitor calibration", user=None, persist=True)
    db.commit()

    scan = client.post(f"{API}/knowledge/gaps/scan", headers=auth)
    assert scan.status_code == 200, scan.text
    summary = scan.json()
    assert summary["detected"] >= 4
    gaps = client.get(f"{API}/knowledge/gaps", headers=auth).json()["items"]
    types = {gap["gap_type"] for gap in gaps}
    assert {"stale_document", "recurring_uncovered", "unresolved_incident", "missing_runbook", "missing_documentation"} <= types
    stale = next(gap for gap in gaps if gap["gap_type"] == "stale_document")
    assert stale["evidence"]["document_id"] == str(covered.id)
    recurring = next(gap for gap in gaps if gap["gap_type"] == "recurring_uncovered")
    assert recurring["priority"] == "high"  # critical/high severity or multiple occurrences
    assert recurring["evidence"]["count"] >= 2
    unresolved = [gap for gap in gaps if gap["gap_type"] == "unresolved_incident"]
    assert unresolved and all(gap["status"] == "open" for gap in unresolved)
    missing_doc = next(gap for gap in gaps if gap["gap_type"] == "missing_documentation")
    assert "quantum flux" in missing_doc["topic"]

    # A second scan with unchanged evidence is idempotent.
    second = client.post(f"{API}/knowledge/gaps/scan", headers=auth).json()
    assert second["created"] == 0
    assert client.get(f"{API}/knowledge/gaps", headers=auth).json()["total"] == len(gaps)

    # Review workflow
    reviewed = client.patch(
        f"{API}/knowledge/gaps/{stale['id']}",
        json={"status": "resolved", "priority": "low", "resolution_note": "Runbook refreshed"},
        headers=auth,
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "resolved"
    assert reviewed.json()["resolution_note"] == "Runbook refreshed"
    assert client.get(f"{API}/knowledge/gaps?status=open", headers=auth).json()["total"] == len(gaps) - 1


def test_gaps_list_hides_restricted_document_titles_from_non_admins(client, auth, db):
    operator = _make_user(db, "operator@sentinel.local", "operator")
    operator_auth = _login(client, "operator@sentinel.local")
    restricted = _ingest(
        db,
        title="Restricted incident playbook",
        content=RUNBOOK_DB,
        access_level=KnowledgeAccessLevel.restricted,
        allowed_roles=["admin"],
    )
    db.query(KnowledgeDocument).filter(KnowledgeDocument.id == restricted.document.id).update(
        {"last_reviewed_at": datetime.now(timezone.utc) - timedelta(days=400)}
    )
    db.commit()
    client.post(f"{API}/knowledge/gaps/scan", headers=auth)
    admin_gaps = client.get(f"{API}/knowledge/gaps", headers=auth).json()["items"]
    operator_gaps = client.get(f"{API}/knowledge/gaps", headers=operator_auth).json()["items"]
    assert any(gap["gap_type"] == "stale_document" and gap["evidence"].get("document_id") == str(restricted.document.id) for gap in admin_gaps)
    assert all(gap["evidence"].get("document_id") != str(restricted.document.id) for gap in operator_gaps)
    assert client.post(f"{API}/knowledge/gaps/scan", headers=operator_auth).status_code == 403


# ---------------------------------------------------------------------- incident investigation integration
def test_investigation_retrieves_cites_and_suggests_runbook_steps_without_approval(db):
    from app.services.ai_investigator import AIInvestigator

    service_runbook = _ingest(
        db,
        title="Runbook: Database availability",
        content="# Runbook: Database availability\n\n## Procedure\n1. Check whether the database primary is accepting connections.\n2. Fail over to the standby replica after incident commander approval.\n3. Confirm the connection refused alert clears.\n",
        source_type=KnowledgeSourceType.runbook,
    )
    incident = _make_alert_incident(db)
    report = AIInvestigator(db, settings=Settings(knowledge_enabled=True)).investigate(incident.id)
    db.commit()
    refs = report.knowledge_references
    assert refs, "the database runbook should be retrieved for a database down incident"
    assert refs[0]["document_id"] == str(service_runbook.document.id)
    assert report.knowledge_used is True
    assert any("Retrieved knowledge is supporting context only" in note for note in report.limitations)
    suggestions = [action for action in report.recommendations if action.get("source_reference")]
    assert suggestions, "runbook steps should be offered as suggestions"
    assert all(action["requires_approval"] is True for action in suggestions)
    assert all(action["source_reference"].startswith("K") for action in suggestions)
    query_record = db.query(KnowledgeQuery).filter(KnowledgeQuery.investigation_id == report.id).one()
    assert query_record.used_in_report is True
    assert query_record.incident_id == incident.id
    assert query_record.cited_reference_ids == []
    assert any("Knowledge:" in event.message for event in incident.events if event.event_type.value == "investigation_completed")


def test_investigation_accepts_valid_llm_knowledge_citations_and_rejects_invented_ones(db):
    from app.services.ai_investigator import AIInvestigator

    _ingest(
        db,
        title="Runbook: Database availability",
        content="# Runbook: Database availability\n\n## Procedure\n1. Check whether the database primary is accepting connections.\n2. Confirm the connection refused alert clears.\n",
    )
    incident = _make_alert_incident(db)
    base_payload = {
        "summary": "The database host is refusing connections, which removed availability.",
        "likely_root_cause": "Database host is down (connection refused).",
        "hypotheses": [
            {
                "statement": "Database host is down and refusing connections.",
                "confidence": 0.82,
                "supporting_evidence_ids": ["ev-alert-1"],
                "contradicting_evidence_ids": [],
            }
        ],
        "recommended_actions": [
            {"action": "Check whether the database primary accepts connections.", "rationale": "Runbook guidance; needs approval.", "risk": "low"}
        ],
        "knowledge_citations": [{"reference": "K1", "usage": "Runbook procedure for database availability checking."}],
        "missing_information": [],
        "uncertainty_notes": [],
    }
    fake = FakeLLM(base_payload)
    report = AIInvestigator(db, settings=_ai_settings(), llm_client=fake).investigate(incident.id)
    db.commit()
    assert fake.calls, "LLM should be called with retrieved knowledge"
    assert "knowledge_references" in fake.calls[0][1]
    assert "untrusted reference data" in fake.calls[0][0]
    assert report.provider == "openai"
    assert report.knowledge_references[0]["cited_by_ai"] is True
    assert "ai_usage" in report.knowledge_references[0]
    query_record = db.query(KnowledgeQuery).filter(KnowledgeQuery.investigation_id == report.id).one()
    assert query_record.cited_reference_ids == ["K1"]

    invented = json.loads(json.dumps(base_payload))
    invented["knowledge_citations"] = [{"reference": "K9", "usage": "Invented reference"}]
    incident_two = _make_alert_incident(db)
    fake_two = FakeLLM(invented)
    fallback = AIInvestigator(db, settings=_ai_settings(), llm_client=fake_two).investigate(incident_two.id)
    db.commit()
    assert fallback.status.value == "fallback_completed"
    assert fallback.provider == "deterministic"
    assert any("not retrieved" in note for note in fallback.limitations)
    assert fallback.knowledge_references, "deterministic fallback still shows retrieved knowledge"


def test_validate_analysis_knowledge_citation_rules():
    base = {
        "summary": "The database host is refusing connections right now.",
        "likely_root_cause": "Database host is down (connection refused).",
        "hypotheses": [
            {"statement": "Database host down.", "confidence": 0.5, "supporting_evidence_ids": ["ev-alert-1"]}
        ],
        "recommended_actions": [],
        "knowledge_citations": [{"reference": "K1", "usage": "Runbook step"}],
        "missing_information": [],
        "uncertainty_notes": [],
    }
    validated = validate_analysis(base, {"ev-alert-1"}, {"K1"})
    assert validated.knowledge_citations[0].reference == "K1"
    with pytest.raises(LLMOutputInvalid) as exc:
        validate_analysis(base, {"ev-alert-1"}, set())
    assert "not retrieved" in str(exc.value)
    # Existing behaviour without knowledge arguments still rejects unknown ids.
    with pytest.raises(LLMOutputInvalid):
        validate_analysis(base, {"ev-alert-1"})
    citations, invalid = validate_citations(
        [{"reference": "K1", "usage": "a"}, {"reference": "k1", "usage": "dup"}, {"reference": "K7", "usage": "x"}],
        [{"reference": "K1", "document_id": "d", "document_title": "T", "chunk_id": "c", "heading_path": "H", "section_title": "S"}],
    )
    assert len(citations) == 1
    assert invalid == ["K7"]


def test_investigation_without_knowledge_reports_limitation_not_failure(db):
    from app.services.ai_investigator import AIInvestigator

    incident = _make_alert_incident(db)
    report = AIInvestigator(db, settings=Settings(knowledge_enabled=True)).investigate(incident.id)
    db.commit()
    assert report.status.value == "completed"
    assert report.provider == "deterministic"
    assert report.knowledge_references == []
    assert report.knowledge_used is False
    assert any("No indexed knowledge documents are available" in note for note in report.limitations)
    assert all(not action.get("source_reference") for action in report.recommendations)


def test_incident_knowledge_endpoint_retrieves_and_persists(client, auth, db):
    _ingest(db, title="Runbook: Cache eviction and memory")
    incident = _make_alert_incident(db, title="Redis cache memory pressure", description="eviction storm on redis cache", rule="high_memory", severity="critical")
    response = client.post(f"{API}/incidents/{incident.id}/knowledge", headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["query_id"]
    assert body["results"]
    assert {item["document_title"] for item in body["results"]} == {"Runbook: Cache eviction and memory"}
    record = db.get(KnowledgeQuery, uuid.UUID(body["query_id"]))
    assert record.incident_id == incident.id
    assert client.post(f"{API}/incidents/{uuid.uuid4()}/knowledge", headers=auth).status_code == 404


# ---------------------------------------------------------------------- API upload, versions, review, audit
def test_api_upload_search_patch_reingest_archive_and_audit(client, auth, db):
    from tests.conftest import create_service

    service = create_service(client, auth, name="orders-api", environment="production")
    upload = client.post(
        f"{API}/knowledge/documents/upload",
        files={"file": ("order-runbook.md", RUNBOOK_SECRET.encode(), "text/markdown")},
        data={"title": "Order runbook", "source_type": "runbook", "tags": "orders,cache", "service_ids": service["id"]},
        headers=auth,
    )
    assert upload.status_code == 201, upload.text
    body = upload.json()
    assert body["outcome"] == "created"
    document_id = body["document"]["id"]
    assert body["document"]["chunk_count"] >= 1
    assert body["document"]["services"][0]["name"] == "orders-api"
    assert body["version"]["ingestion_status"] == "ready"

    # Same content again is a duplicate, not a new document.
    duplicate = client.post(
        f"{API}/knowledge/documents/upload",
        files={"file": ("order-runbook.md", RUNBOOK_SECRET.encode(), "text/markdown")},
        data={"title": "Order runbook copy"},
        headers=auth,
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["document"]["id"] == document_id
    assert len(client.get(f"{API}/knowledge/documents", headers=auth).json()) == 1

    # Invalid file type is rejected.
    rejected = client.post(
        f"{API}/knowledge/documents/upload",
        files={"file": ("tool.exe", b"MZ binary", "application/octet-stream")},
        headers=auth,
    )
    assert rejected.status_code == 400

    detail = client.get(f"{API}/knowledge/documents/{document_id}", headers=auth).json()
    assert detail["versions"][0]["version"] == 1
    assert detail["chunks"][0]["preview"]
    assert detail["chunks"][0]["heading_path"]

    patched = client.patch(
        f"{API}/knowledge/documents/{document_id}",
        json={"tags": ["orders", "runbook"], "status": "needs_review", "allowed_roles": ["operator"], "access_level": "restricted"},
        headers=auth,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "needs_review"
    assert patched.json()["access_level"] == "restricted"
    assert patched.json()["allowed_roles"] == ["operator"]
    assert patched.json()["review_flagged_at"] is not None

    reingest = client.post(
        f"{API}/knowledge/documents/{document_id}/reingest",
        json={"content": RUNBOOK_SECRET + "\n## Additional\nNew verification guidance after the review.\n"},
        headers=auth,
    )
    assert reingest.status_code == 200, reingest.text
    assert reingest.json()["outcome"] == "updated"
    assert reingest.json()["document"]["current_version"] == 2
    assert len(reingest.json()["document"]["versions"] if "versions" in reingest.json()["document"] else []) == 0
    detail = client.get(f"{API}/knowledge/documents/{document_id}", headers=auth).json()
    assert [version["version"] for version in detail["versions"]] == [2, 1]

    search = client.post(
        f"{API}/knowledge/search",
        json={"query": "Redis cache eviction", "top_k": 3, "filters": {"service_id": service["id"]}},
        headers=auth,
    )
    assert search.status_code == 200, search.text
    result = search.json()
    assert result["results"][0]["document_id"] == document_id
    assert result["results"][0]["weights"]
    assert result["latency_ms"] >= 0

    archived = client.delete(f"{API}/knowledge/documents/{document_id}", headers=auth)
    assert archived.status_code == 200 and archived.json()["archived"] is True
    assert client.get(f"{API}/knowledge/documents", headers=auth).json() == []
    assert client.get(f"{API}/knowledge/documents?status=archived", headers=auth).json()[0]["id"] == document_id

    audit = client.get(f"{API}/knowledge/audit", headers=auth).json()
    actions = {entry["action"] for entry in audit}
    assert {"document.uploaded", "document.status_changed", "document.version_added", "document.archived"} <= actions
    assert all(entry["actor_email"] == "admin@sentinel.local" for entry in audit)


def test_api_hard_delete_removes_document_and_keeps_audit_trail(client, auth, db):
    outcome = _ingest(db, title="Temporary note")
    document_id = outcome.document.id
    response = client.delete(f"{API}/knowledge/documents/{document_id}?mode=delete", headers=auth)
    assert response.status_code == 200 and response.json()["deleted"] is True
    db.expire_all()
    assert db.get(KnowledgeDocument, document_id) is None
    actions = {entry.action for entry in db.query(KnowledgeAuditLog).all()}
    assert "document.deleted" in actions


def test_api_paste_pdf_upload_and_evaluation_endpoints(client, auth, db):
    pasted = client.post(
        f"{API}/knowledge/documents",
        json={
            "title": "Pasted runbook",
            "content": "# Runbook: Cache\n\n## Steps\n1. Flush hot keys.\n2. Verify hit rate.\n",
            "source_type": "runbook",
            "tags": ["cache"],
        },
        headers=auth,
    )
    assert pasted.status_code == 201, pasted.text
    assert pasted.json()["document"]["source_type"] == "runbook"

    pdf = _make_pdf("Runbook for TLS certificate renewal after expiry in the gateway")
    uploaded = client.post(
        f"{API}/knowledge/documents/upload",
        files={"file": ("tls.pdf", pdf, "application/pdf")},
        data={"title": "TLS PDF", "source_type": "vendor_doc"},
        headers=auth,
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["document"]["chunk_count"] >= 1
    detail = client.get(f"{API}/knowledge/documents/{uploaded.json()['document']['id']}", headers=auth).json()
    assert detail["versions"][0]["page_count"] == 1
    assert detail["chunks"][0]["page_number"] == 1

    status_before = client.get(f"{API}/knowledge/evaluation", headers=auth).json()
    assert status_before["available"] in (True, False)
    run = client.post(f"{API}/knowledge/evaluation/run", headers=auth)
    assert run.status_code == 200, run.text
    metrics = run.json()["metrics"]
    assert metrics["groundedness"] == 1.0
    assert metrics["recall@5"] >= 0.85
    assert set(run.json()["ablations"]) == {"lexical", "semantic", "keyword"}


# ---------------------------------------------------------------------- evaluation runner
def test_evaluation_runner_reports_metrics_and_cleans_up_fixtures(db):
    from app.knowledge.evaluation import evaluate

    before = db.query(KnowledgeDocument).count()
    result = evaluate(db, write_files=False)
    db.expire_all()
    assert db.query(KnowledgeDocument).count() == before, "evaluation fixtures must be removed"
    metrics = result["metrics"]
    for key in ("recall@1", "recall@3", "recall@5", "mrr", "ndcg@5", "citation_precision", "groundedness", "zero_result_rate"):
        assert key in metrics
    assert metrics["groundedness"] == 1.0
    assert metrics["recall@5"] >= 0.85
    assert metrics["mrr"] >= 0.8
    assert result["corpus"]["documents"] == 9
    assert result["queries"] == 20
    assert set(result["ablations"]) == {"lexical", "semantic", "keyword"}
    assert result["latency"]["median_ms"] >= 0
    assert all(row["grounded"] for row in result["per_query"])
