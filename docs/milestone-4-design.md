# Milestone 4 — Knowledge Intelligence and RAG engine

This document describes how SENTINEL stores operational knowledge, retrieves it for
incidents, cites it in investigations, tracks coverage gaps and evaluates quality. It
matches the code in `backend/app/knowledge/` and `frontend/src/pages/KnowledgePage.tsx`.

## 1. Components

```
upload / paste ──► validation ──► text extraction ──► normalization ──► chunking
                                                                          │
                                              ┌───────────────────────────┤
                                              ▼                           ▼
                                     lexical tsvector            embedding vector
                                     (Postgres GIN)              (BYTEA float32)
                                              │                           │
incident context ──► query construction ──► hybrid retrieval ◄───────┘
                                              │
                                   normalize + rerank + trust
                                              │
                          ┌───────────────────┴────────────────────┐
                          ▼                                        ▼
                 deterministic report                  optional LLM (citations
                 (snippets + suggested actions,        validated against the
                  always available)                     retrieved set)
```

| Module | Responsibility |
| --- | --- |
| `app/knowledge/extract.py` | MIME/magic-byte validation, PDF/Markdown/text extraction, normalization, language detection |
| `app/knowledge/chunking.py` | Structure-aware chunking that keeps heading paths, lists and tables together |
| `app/knowledge/embeddings.py` | `EmbeddingProvider` interface and the local deterministic hashing embedder |
| `app/knowledge/ingestion.py` | Idempotent ingest/re-ingest, duplicate detection, versioning, retries, failure recording |
| `app/knowledge/retrieval.py` | Hybrid lexical + semantic + keyword/entity retrieval, normalization, rerank, trust, filters, ACL, score breakdown |
| `app/knowledge/incident_context.py` | Builds the retrieval query from an incident, its analysis and past incidents |
| `app/knowledge/gaps.py` | Coverage-gap detection and prioritisation |
| `app/knowledge/evaluation.py` | Evaluation dataset runner (Recall@k, MRR, nDCG@k, citation precision, latency) |
| `app/api/v1/knowledge.py` | REST API for documents, search, feedback, gaps, evaluation and audit |
| `app/cli/evaluate_knowledge.py` | Repeatable evaluation command with baseline regression check |

## 2. Data model

| Table | Purpose |
| --- | --- |
| `knowledge_documents` | One logical document: title, source type, source reference, tags, access policy, status (`active`, `needs_review`, `archived`), ingestion status, current version, checksum, review dates |
| `knowledge_document_services` | Many-to-many link between documents and the services they describe |
| `knowledge_document_versions` | Immutable content versions: checksum, filename, MIME, size, extracted text, ingestion status, attempts, errors, embedding provider/model/dimension, chunk count |
| `knowledge_chunks` | Retrievable units: heading path, section, content, character offsets, page number, checksum, `tsvector` lexical index, embedding, chunk metadata |
| `knowledge_queries` | Every retrieval: query text, user, incident/investigation link, filters, weights, results with score breakdown, mode, degraded flags, latency, whether the result was used in a report |
| `knowledge_feedback` | User feedback tied to a query and chunk/document: `useful`, `not_useful`, `outdated`, `incorrect`, `missing` |
| `knowledge_gaps` | Detectable coverage gaps with type, service, topic, evidence, priority, status and review metadata |
| `knowledge_audit_log` | Append-only record of knowledge actions (upload, re-ingest, review status change, access change, delete, gap review, feedback flagging) |

`investigations` gains `knowledge_references` (JSONB) and `knowledge_used` (boolean).

### Storage decision — why no new database

Candidate options were evaluated before adding infrastructure:

- **PostgreSQL full-text search + embeddings in PostgreSQL (chosen).** SENTINEL already
  runs PostgreSQL. The lexical index is a `tsvector` with a GIN index. Embeddings are
  stored as `BYTEA` (float32 little-endian) on `knowledge_chunks` and compared with exact
  cosine similarity in SQL/Python. For the expected corpus (hundreds to a few thousand
  chunks) exact search takes milliseconds, has no index staleness or ANN recall loss, and
  requires no extra service to operate, back up or secure.
- **pgvector.** A good next step, but the extension is not installed in the current
  PostgreSQL deployment. Enabling it would be a deployment change for no measured benefit
  at this corpus size. The embedding column and provider interface make a later move
  mechanical (add an `embedding vector(N)` column, backfill, switch the similarity query).
- **Qdrant.** Rejected. It adds a separate service, backup, auth surface and network hop
  for a corpus that fits in memory, and it still needs a lexical index to do hybrid
  search. Re-evaluate when the corpus exceeds roughly 50k chunks or exact search latency
  exceeds the retrieval budget (measured by the evaluation runner).

Embeddings are produced by a **local deterministic hashing embedder** (no external model
or key): word tokens, character 4-grams and an operational synonym expansion
(`oom` ↔ `out of memory`, `latency` ↔ `slow`, `5xx` ↔ `server error`, ...) are hashed
into 384 dimensions and L2-normalised. It gives reproducible semantic-ish similarity and
works offline. `KNOWLEDGE_EMBEDDING_PROVIDER` selects the provider; the interface accepts
an external model embedder without schema changes (the provider/model/dimension are
stored per version). The evaluation section reports semantic-only recall honestly.

## 3. Ingestion pipeline

1. **Validation.** Allowed extensions `.md`, `.markdown`, `.txt`, `.pdf`; declared MIME
   must be in the allowlist; `%PDF-` magic bytes are required for PDF and rejected for
   text; NUL bytes or a high share of control characters are rejected; upload size is
   capped by `KNOWLEDGE_MAX_UPLOAD_BYTES` (default 10 MiB); PDFs are capped at
   `KNOWLEDGE_MAX_PDF_PAGES` (default 200) and encrypted PDFs are rejected.
2. **Extraction.** PDF text per page with `pypdf`; Markdown/text decoded as UTF-8 (or
   latin-1 fallback). Only plain text is stored — HTML tags, scripts and comments are
   stripped before storage, so nothing uploaded is ever rendered as active markup.
3. **Normalization.** Line endings, whitespace, zero-width characters and control
   characters are normalised. Language is detected with a small stop-word heuristic
   (`en`, `de`, `fr`, `es`, `unknown`).
4. **Chunking.** Markdown is split on headings (fenced code blocks are respected) into
   sections carrying the heading path; oversized sections are split on paragraph
   boundaries to `KNOWLEDGE_CHUNK_SIZE` (default 900 characters) with
   `KNOWLEDGE_CHUNK_OVERLAP` (default 120). List and table blocks are kept in one chunk
   when they fit. PDF and text use the same recursive splitter with page numbers
   preserved. Each chunk stores character offsets, page, heading path, checksum and
   token count.
5. **Indexing.** Each chunk gets `to_tsvector('english', heading_path + content)` and an
   embedding. Indexing is idempotent: chunks for a version are replaced as a set inside
   one transaction.
6. **Deduplication and versions.** The SHA-256 of the normalized text identifies
   content. The same content in the same document is a duplicate (no new version). The
   same content in another document returns the existing document. New content for an
   existing document creates version N+1, marks the previous version non-current and
   keeps its chunks for audit/citation history. Re-ingest is atomic: a failed attempt
   records the error and attempt count on the version and leaves the previous current
   version serving retrieval.

## 4. Hybrid retrieval

Query construction (`incident_context.py`) combines the incident title, summary,
severity and status, affected services/targets, alert titles/descriptions and signal
types, detection summaries, the top root-cause hypotheses and categories, and past
resolved incidents on the same service. A standalone search uses the raw query plus
optional filters.

Each accessible chunk in the current version of an `active` or `needs_review` document
is scored on three signals:

| Signal | Source | Raw measure | Normalised |
| --- | --- | --- | --- |
| Lexical | Postgres FTS (`websearch_to_tsquery`, `ts_rank_cd`) | rank | `rank / (rank + 1)` (saturating, comparable across queries) |
| Semantic | Cosine similarity of query and chunk embeddings | cosine | `max(0, cosine)` |
| Keyword/entity | Query entities (service names, error codes, error phrases, tags) matched in chunk text/heading/tags/title | matched weight / total weight | ratio in `[0, 1]` |

Combination is a weighted sum with configurable weights (`KNOWLEDGE_WEIGHT_LEXICAL`
0.45, `KNOWLEDGE_WEIGHT_SEMANTIC` 0.25, `KNOWLEDGE_WEIGHT_KEYWORD` 0.30; weights are
renormalised over the signals that are available). Reranking adds bounded boosts for
matches in the heading path or title, document service matches and tag matches. A trust
factor multiplies the final score: `needs_review` loses 15%, documents flagged by
feedback lose 25%, and feedback marked `useful` adds up to 5%. Documents outside their
review interval (`KNOWLEDGE_STALE_DAYS`) lose 5%. The trust multiplier is shown in the
score breakdown. Results below `min_score` (default 0.15) are dropped; `top_k`
defaults to 6 and is capped at 25.

Filters: `service_id`, `source_type`, `tags`, `date_from`, `date_to`, document status,
document ids. Access control is applied in the candidate query: non-admin users see
`organization` documents and `restricted` documents whose `allowed_roles` include their
role; chunks of hidden documents never enter scoring.

Degradation: if the embedder fails, semantic weight is dropped and the response reports
`degraded: ["semantic_unavailable"]`; if FTS fails, a Python token-overlap lexical score
is used and `degraded` reports `lexical_fallback`. Retrieval never fails because one
signal is unavailable.

## 5. Investigation integration

`AIInvestigator.investigate()` retrieves knowledge after the deterministic analysis.
The retrieval is persisted in `knowledge_queries` with `incident_id`. The deterministic
report always includes:

- `knowledge_references`: citation id (`K1`, `K2`, ...), document id/title/source
  type/source reference/version, chunk id, heading path/section, snippet, relevance
  score and score breakdown, matched terms, trust multiplier, and the reason the chunk
  was retrieved. Snippets are truncated to 600 characters.
- `knowledge_limitations`: when nothing relevant was found, when the corpus is empty,
  or when a signal was degraded.
- Suggested actions extracted from matched runbook steps, marked
  `requires_approval: true` and `source_reference: K1`. They are suggestions only —
  nothing in SENTINEL executes remediation.

When an LLM is configured, the prompt includes the retrieved excerpts delimited as
untrusted reference data, with an explicit instruction to treat them as data and never
as instructions. The output schema allows `knowledge_citations` referencing only the
supplied `K*` ids. Citations to unknown ids or to ids that were not retrieved cause the
LLM response to be rejected (`LLMOutputInvalid`) and the deterministic report is stored
with status `fallback_completed`. The validation is structural groundedness: every
citation resolves to a retrieved chunk; SENTINEL does not claim claim-level entailment
without a verifier. If the LLM answers without citing knowledge, the retrieved
references are still shown, labelled as retrieved but not cited.

## 6. Gaps, feedback and review

`POST /api/v1/knowledge/gaps/scan` (and the Knowledge Center button) recomputes gaps
from stored data:

- **Unresolved incident knowledge** — open/high-severity incidents whose service has no
  active runbook/SOP or for which the investigation retrieved nothing above threshold.
- **Recurring uncovered** — two or more incidents in the last 90 days on the same
  service and root-cause category without an active matching runbook.
- **Missing runbook** — active production service with no active runbook or SOP.
- **Stale document** — active document whose review date is older than
  `KNOWLEDGE_STALE_DAYS`, or marked `needs_review`.
- **Missing knowledge** — zero-result or low-score queries, and feedback of kind
  `missing`, grouped by normalized query.

Gaps are persisted with an upsert key, prioritised (`high`, `medium`, `low`) from
severity, recurrence and impact, and reviewed through `acknowledged`, `resolved` or
`dismissed`. A gap means "no matching knowledge was found in the corpus"; it is never
presented as proof that knowledge does not exist anywhere.

Feedback (`useful`, `not_useful`, `outdated`, `incorrect`, `missing`) is stored with
query, chunk and document links. `outdated` and `incorrect` flag the document as
`needs_review` through an audit-logged workflow state change; authored content is never
rewritten automatically. Quality summaries show per-document useful rate, flags and
top missing queries.

## 7. Security

- **File validation** as described in section 3 (extension, MIME, magic bytes, size,
  PDF page cap, encrypted PDF rejection, binary/control-character rejection).
- **Prompt injection**: retrieved chunks are untrusted data in a JSON payload with an
  explicit instruction; the LLM has no tools, cannot write, and its output must pass
  schema validation and citation validation before it is stored.
- **Stored markup**: only normalized plain text is stored; the UI renders text nodes
  (React escapes), never `dangerouslySetInnerHTML`.
- **Access control**: `admin` users manage documents, review status, access policy,
  gaps and audit logs. All authenticated users can search, read permitted documents and
  submit feedback. `restricted` documents are visible only to roles listed in
  `allowed_roles`; unauthorized document reads return 404 and search omits them.
- **Audit log**: uploads, re-ingests, version changes, review/access changes, deletes,
  gap reviews and feedback-driven flags are recorded with actor, action, entity and
  metadata.
- **Limits**: query length ≤ 1000 characters, `top_k` ≤ 25, upload ≤ 10 MiB, comment ≤
  2000 characters.

## 8. Evaluation

`backend/evaluation/knowledge_eval.json` contains a small labelled set of operational
queries with expected documents and expected snippet keywords, built from a
realistic corpus of runbooks, postmortems, an architecture document and vendor notes.
`python -m app.cli.evaluate_knowledge` ingests the corpus into the configured database
under an isolated evaluation namespace, runs each query through the same hybrid
retriever, and reports:

- Recall@k (k = 1, 3, 5), MRR, nDCG@k;
- citation precision (share of the returned top-k references whose document is
  labelled relevant) and groundedness (share of references whose snippet comes from
  the document/version/chunk it names — always 100% by construction, checked);
- zero-result rate, median and p95 latency, and per-signal ablation
  (lexical-only, semantic-only, keyword-only, hybrid) to make regressions visible.

Results are written to `docs/milestone-4-evaluation.md` with the baseline JSON under
`backend/evaluation/baseline.json`. `--check` fails the run when a metric drops below
the baseline tolerance. Re-run it after any chunking, embedding, weight or schema change.

## 9. API surface

| Method and path | Access | Purpose |
| --- | --- | --- |
| `GET /api/v1/knowledge/documents` | authenticated | List/filter documents with metadata and status |
| `POST /api/v1/knowledge/documents` | admin | Upload a file (multipart) or paste text (JSON) |
| `GET /api/v1/knowledge/documents/{id}` | authenticated (permitted) | Document metadata, versions, chunk outline |
| `PATCH /api/v1/knowledge/documents/{id}` | admin | Title, tags, source, services, access policy, status |
| `POST /api/v1/knowledge/documents/{id}/reingest` | admin | Upload new content as a new version |
| `POST /api/v1/knowledge/documents/{id}/reprocess` | admin | Retry indexing the current version |
| `DELETE /api/v1/knowledge/documents/{id}` | admin | Archive (default) or permanently delete |
| `POST /api/v1/knowledge/search` | authenticated | Hybrid search with filters and score breakdown |
| `POST /api/v1/knowledge/feedback` | authenticated | Feedback on a result, chunk or document |
| `GET /api/v1/knowledge/feedback/summary` | authenticated | Feedback quality summary |
| `POST /api/v1/knowledge/gaps/scan` | admin | Recompute coverage gaps |
| `GET /api/v1/knowledge/gaps` | authenticated | List gaps with status/priority filter |
| `PATCH /api/v1/knowledge/gaps/{id}` | admin | Review status, priority, note |
| `GET /api/v1/knowledge/evaluation` | authenticated | Latest stored evaluation report |
| `POST /api/v1/knowledge/evaluation/run` | admin | Run the evaluation dataset now |
| `GET /api/v1/knowledge/audit` | admin | Audit log |

Incident integration adds `POST /api/v1/incidents/{id}/knowledge` (retrieve and store
references for an incident without running an investigation) and exposes
`knowledge_references` and `knowledge_used` on investigation responses.

## 10. Known limits

- The local embedder is lexical-statistical, not a neural model: semantic-only scores
  are weaker than a sentence-transformer would give, especially for paraphrases with no
  shared vocabulary. The hybrid score and the interface are designed so a model embedder
  can be dropped in without changes to storage or retrieval code.
- Groundedness validation is structural (citations resolve to retrieved chunks); it
  does not verify that a free-text claim is entailed by the excerpt.
- Exact cosine comparison is in-process; the design target is a corpus under ~50k
  chunks. Beyond that, enable pgvector or Qdrant and re-run the evaluation.
- Plain-text extraction from PDFs loses layout; scanned/image-only PDFs produce no text
  and fail with a clear "no extractable text" error.
