# Agent Communication Bridge — architecture

Status: **Phase 0 — design only; consistency-reviewed against the other bridge
documents; no implementation exists.**

Companion documents:

- [Security model](security-model.md)
- [API contract](api-contract.md)
- [Implementation roadmap](implementation-roadmap.md)
- [Bridge README](../README.md)

## What it is

The SENTINEL Agent Communication Bridge (`sentinel-agent-bridge`) is an isolated
MCP server that holds the coordination state for two independent coding agents,
**M16** and **M17**, and exposes a small, role-scoped tool surface to:

- **M16** and **M17** — each with its own credential and its own channel;
- **ChatGPT** (the `coordinator` principal) — read-only cross-channel status;
- **humans** — a separate control plane for task intake, review decisions,
  approval decisions, blocker resolution and credential management.

It is a **record-and-gate** service. It stores tasks, progress, test results,
blockers, review requests and approval requests. It never executes git, CI,
deployments, shell commands or code, and it does not run or edit SENTINEL.

## Constraints from the repository (observed at commit `da7d922`)

- Branch: `feature/agent-bridge`; repository `BinaryLoops/sentinal`.
- Backend conventions: Python 3.11+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL,
  pydantic-settings; error envelope `{"error": {"code", "message", "details"}}`;
  health endpoints at `/api/health` and `/api/health/ready`; log redaction filter
  in `backend/app/core/logging.py`; token hashing and constant-time comparison in
  `backend/app/core/secrets.py`; permissions in `backend/app/security/permissions.py`.
- Milestone 16 is documentation only on this branch (design and P0 contract freeze);
  no M16 implementation, migration, route or frontend page is present. No M17
  document or code exists.
- There is no MCP dependency in the repository and no virtualenv in the inspected
  workspace. System Python is 3.11.2, Node is 24.22.3.
- The bridge therefore gets its own package, virtualenv, process, database,
  migration chain and configuration namespace. Phase 0 adds only Markdown files.

## System context

```mermaid
flowchart LR
    M16["Agent M16<br/>role m16_agent<br/>channel m16"]
    M17["Agent M17<br/>role m17_agent<br/>channel m17"]
    GPT["ChatGPT connector<br/>role coordinator"]
    HUM["Human operator<br/>roles admin, approver"]
    BRIDGE["sentinel-agent-bridge<br/>/mcp  /admin/v1  /health*"]
    DB[("bridge Postgres<br/>sentinel_bridge")]
    SENT["SENTINEL backend / frontend<br/>(not connected)"]

    M16 -->|"HTTPS + agent bearer<br/>MCP tools"| BRIDGE
    M17 -->|"HTTPS + agent bearer<br/>MCP tools"| BRIDGE
    GPT -->|"HTTPS + OAuth 2.1 bearer<br/>get_agent_status only"| BRIDGE
    HUM -->|"HTTPS + operator bearer<br/>control plane"| BRIDGE
    BRIDGE -->|"SQL / psycopg"| DB
    BRIDGE -. "no import, no shared DB,<br/>no shared secret, no calls" .-> SENT
```

The bridge has no runtime relationship with the SENTINEL backend or frontend.
The dash-dot line is an explicit non-connection, not a planned one.

## Components

| Component | Responsibility | Planned location (Phase 1+) |
|---|---|---|
| HTTP host | FastAPI/Starlette application hosting `/mcp`, `/admin/v1`, `/health`, `/health/ready`, and OAuth 2.1 endpoints | `src/agent_bridge/app.py` |
| MCP surface | Streamable HTTP transport, JSON-RPC 2.0, tool schemas, the seven tool handlers | `src/agent_bridge/mcp/`, `src/agent_bridge/tools/` |
| AuthN | Resolves `Authorization: Bearer` to a principal; agent/operator token verification, OAuth 2.1 authorization server and resource-server checks, scope and role binding | `src/agent_bridge/auth/` |
| AuthZ | Role → tool/surface permission matrix; channel/agent ownership check on every resource access | `src/agent_bridge/auth/`, `src/agent_bridge/domain/access.py` |
| Domain services | Task lifecycle, reviews, blockers, approvals, idempotency, next-task claiming, audit writes | `src/agent_bridge/domain/` |
| Persistence | SQLAlchemy 2 models, repositories, bridge-only Alembic migrations | `src/agent_bridge/db/`, `alembic/` |
| Control plane | Admin/approver HTTP endpoints and a thin operator CLI client | `src/agent_bridge/admin/`, `src/agent_bridge/cli.py` |
| Audit and logging | Append-only hash-chained audit table; structured logs with secret redaction | `src/agent_bridge/audit/` |
| Health | Liveness and readiness checks | `src/agent_bridge/health.py` |
| Packaging | Isolated Python package `agent_bridge`, pinned dependencies, own Dockerfile and compose file | `pyproject.toml`, `Dockerfile`, `docker-compose.yml` |

Planned runtime stack, pending Phase 1 pins: Python 3.11+, the official Python
MCP SDK with Streamable HTTP support, FastAPI/Uvicorn, SQLAlchemy 2, Alembic,
psycopg 3, pydantic v2 and pydantic-settings, pytest and httpx for tests. No
dependency was added in Phase 0. The SDK version and its Streamable HTTP and
structured-output support are verified in Phase 1 before the scaffold is frozen.

## Isolation boundaries

The bridge must remain severable from SENTINEL and from the agents' execution
environments:

| Boundary | Rule |
|---|---|
| Process | Separate process and container; not mounted into the SENTINEL API process. No scheduled worker sharing the SENTINEL lifecycle. |
| Python package | Package name `agent_bridge` under `agent-bridge/`; no `from app...` imports and no copy-paste of SENTINEL modules that pull in backend settings. Conventions are mirrored, code is not shared. |
| Database | Separate PostgreSQL database `sentinel_bridge`, owned by roles `sentinel_bridge_app` (DML only) and `sentinel_bridge_migrator` (DDL). No table in the SENTINEL database is read or written; no SENTINEL migration is chained. |
| Configuration | Own `BRIDGE_*` namespace. Never reads `DATABASE_URL`, `JWT_SECRET`, `ALERTMANAGER_WEBHOOK_TOKEN` or other SENTINEL variables. |
| Network | Inbound only from agents, ChatGPT/MCP clients and human operators through the reverse proxy. No outbound calls to git, GitHub, SENTINEL, LLM APIs or deploy targets. Only the database connection is outbound. |
| Filesystem/repo | No access to the SENTINEL working tree, git operations, CI runners or deploy credentials. Task targets are recorded strings, not paths that are opened. |
| Deployment | Bridge has its own compose file and image; root `docker-compose.yml`, `backend/` and `frontend/` are left unchanged. |

## Channels and principals

A **channel** is a logical work lane, one per agent: `m16` and `m17`. Each channel
has exactly one assigned agent (`m16` ↔ `m16_agent`, `m17` ↔ `m17_agent`). Tasks,
progress, tests, blockers, reviews and approvals all carry `channel_key`.

| Role | Principal | Channel | Surface | Credential |
|---|---|---|---|---|
| `m16_agent` | `agent:m16` | `m16` | `/mcp` | Static high-entropy bearer credential, one per agent |
| `m17_agent` | `agent:m17` | `m17` | `/mcp` | Static high-entropy bearer credential, one per agent |
| `coordinator` | ChatGPT user delegation | none (read across both) | `/mcp` | OAuth 2.1 access token issued by the bridge authorization server |
| `approver` | Human reviewer/approver | none | `/admin/v1` | Operator bearer credential minted only by the local bootstrap CLI (`bridge-admin bootstrap-approver`) on the bridge host |
| `admin` | Human operator | none | `/admin/v1` | Operator bearer credential minted only by the local bootstrap CLI (`bridge-admin bootstrap-admin`) on the bridge host |

Agents never receive coordinator, approver or admin credentials. The coordinator
receives no agent credential. No credential is shared between M16 and M17.
Human credentials cannot be minted, rotated or revoked over HTTP: no `/admin/v1`
endpoint issues them, including for an `admin` caller. An admin therefore cannot
create an approver credential and approve its own agents' work.

## Tool surface

Seven MCP tools, and nothing else on `/mcp`:

| Tool | Mutating? | Allowed caller | Effect |
|---|---|---|---|
| `get_agent_status` | No | `m16_agent` (self), `m17_agent` (self), `coordinator` (both) | Returns agent state, current task, open blockers, pending reviews and approvals |
| `get_next_task` | Yes (claims a task) | Channel's own agent | Returns the agent's in-progress task, or atomically moves the next `assigned` task to `in_progress` and returns it |
| `submit_progress` | Yes | Channel's own agent on an `in_progress` task | Appends a progress report |
| `submit_test_results` | Yes | Channel's own agent on an `in_progress` or `review` task | Appends a structured test result |
| `request_code_review` | Yes | Channel's own agent on an `in_progress` task | Moves task to `review`, opens a review request |
| `report_blocker` | Yes | Channel's own agent on an `in_progress` or `review` task | Opens a blocker (task state unchanged) |
| `request_approval` | Yes | Channel's own agent, per action-type state rule | Creates a pending approval gate |

The full schemas, error codes and idempotency rules are normative in the
[API contract](api-contract.md).

There is intentionally no agent-facing tool to assign tasks, approve reviews,
approve commit/merge/deploy actions, resolve blockers, complete tasks, edit or
delete history, or manage credentials. Those are human control-plane actions.
The Phase 0 tool list does not include a coordinator task-authoring tool;
coordination actions remain with the human control plane for now (see AD-05 and
the roadmap open questions).

## Task lifecycle

Exactly five states: `pending`, `assigned`, `in_progress`, `review`, `completed`.

```mermaid
stateDiagram-v2
    [*] --> pending: admin creates task
    pending --> assigned: admin assigns to channel agent
    assigned --> pending: admin unassigns
    assigned --> assigned: admin reassigns within channel
    assigned --> in_progress: own agent calls get_next_task
    in_progress --> review: own agent calls request_code_review
    review --> completed: approver approves review
    review --> in_progress: approver requests changes
    completed --> [*]
```

| Transition | Trigger | Actor | Guards |
|---|---|---|---|
| create → `pending` | `POST /admin/v1/tasks` | `admin` | Channel exists; required fields valid |
| `pending` → `assigned` | `POST /admin/v1/tasks/{id}/assign` | `admin` | Assignee is the channel's agent |
| `assigned` → `pending` | `POST /admin/v1/tasks/{id}/unassign` | `admin` | Clears assignee |
| `assigned` → `assigned` | `POST /admin/v1/tasks/{id}/assign` | `admin` | Reassignment stays inside the same channel |
| `assigned` → `in_progress` | `get_next_task` | Channel's own agent | Highest priority first, then oldest created; row locked with `FOR UPDATE SKIP LOCKED`; sets `started_at` |
| `in_progress` → `review` | `request_code_review` | Channel's own agent | At least one test result recorded for the task with `commit_sha` equal to the review's `commit_sha`; no open blocker on the task; no open review already |
| `review` → `completed` | Review decision `approved` | `approver` | Review is `requested`; review not decided by an agent or coordinator |
| `review` → `in_progress` | Review decision `changes_requested` | `approver` | Review is `requested`; review request cleared for a later re-request |

Non-transitioning agent events while a task is `in_progress` (or `review`, where
noted): `submit_progress` (`in_progress` only), `submit_test_results`
(`in_progress` or `review`), `report_blocker` (`in_progress` or `review`),
`request_approval` (see approval gates). Every accepted event is appended to
`task_events`; status-changing events and non-transitioning events share that
ledger.

`completed` is terminal in v1. Corrections after completion are new tasks that
reference the earlier task in their description; there is no reopen or delete.

### Next-task selection

1. If the agent has a task in `in_progress`, return that task with
   `claimed: false` and refresh `agents.last_seen_at`. The agent resumes without
   losing work across restarts.
2. Otherwise, if the agent has a task in `review`, return `task: null`,
   `claimed: false` and `agent_state: "waiting_review"`; the agent claims no new
   task until the review is decided.
3. Otherwise select the `assigned` task for the agent's channel ordered by
   `priority DESC, created_at ASC, id ASC` using `SELECT … FOR UPDATE SKIP LOCKED`,
   update it to `in_progress`, append a `task_events` row, and return it with
   `claimed: true`.
4. If none exists, return `task: null` and `agent_state: "idle"`.

An agent has at most one task in `in_progress` or `review` at a time; a partial
unique index on `tasks(assigned_agent_key) WHERE status IN ('in_progress', 'review')`
enforces this beside the claim transaction.

`get_next_task` is idempotent per `idempotency_key`: replaying the same call
returns the same response and does not claim a second task.

### Agent state

`get_agent_status` derives a display state per agent; it is not stored:

- `offline` — `last_seen_at` is null or older than
  `BRIDGE_AGENT_OFFLINE_AFTER_SECONDS` (default 300);
- `blocked` — the current `in_progress`/`review` task has an open blocker;
- `waiting_review` — the current task is `review`;
- `working` — the current task is `in_progress`;
- `idle` — otherwise.

`get_agent_status` also returns counts and lists of open blockers, open reviews and
pending/approved approvals for the agent's task(s), bounded to the 20 most recent
entries per list, plus `last_seen_at` and task counts by status.

## Review flow

1. The agent calls `request_code_review` with a summary, `repository`, `commit_sha`
   and optional branch and files. The task moves to `review`; a `reviews` row is
   created with status `requested` and a partial unique index guarantees at most
   one open review per task.
2. The approver lists open reviews on the control plane, inspects the referenced
   branch/commit outside the bridge (the bridge never fetches code), and records a
   decision: `approved` (task → `completed`) or `changes_requested` (task →
   `in_progress`).
3. A new review request after changes requested creates a new review row; the old
   review stays as an immutable record.

## Blockers

A blocker records that an agent needs a human decision or unblocking. It has
`severity` (`low`, `medium`, `high`, `critical`), `needs`
(`clarification`, `access`, `dependency`, `environment`, `other`), `summary`,
optional `details`, and status `open` or `resolved`. Opening a blocker never
changes the task's five-state status; the agent is shown as blocked via the
derived state, and `request_code_review` is refused while any blocker on the task
is open. Only an `admin` resolves a blocker, with a resolution note.

## Approval gates

Commits, merges and deployments are never authorised by a tool call alone. Each
action type has a dedicated approval record, bound to an immutable target
fingerprint and decided only by a human `approver` on the control plane.

| Action type | Requestable when | Target requirements | Preconditions |
|---|---|---|---|
| `git_commit` | Task is `in_progress` | `repository`, `branch`; optional `commit_sha` | None beyond task ownership |
| `git_merge` | Task is `completed` | `repository`, `commit_sha`, `branch` (source), `target_branch` | Task has an `approved` review for the same `commit_sha` and `repository` |
| `deploy` | Task is `completed` | `repository`, `commit_sha`, `environment`; optional `branch` | Task has an `approved` review for the same task, `repository` and `commit_sha`, and an `approved` or `consumed` `git_merge` approval for the same task, `repository` and `commit_sha` |

Rules that apply to every approval:

- **Human only.** Only a principal with role `approver` can decide. Agents, the
  coordinator and admins cannot approve; the approver principal must differ from
  the requester (which is always an agent in v1).
- **Explicit and specific.** Approval names one action type and one immutable
  target fingerprint: HMAC-SHA-256 with `BRIDGE_APPROVAL_FINGERPRINT_KEY` over
  the canonical target fields, task and action type. The row records the
  `fingerprint_key_version` used. A different branch, commit, environment or
  repository requires a new approval.
- **Pending by default.** Requests are created `pending`; there is no auto-approval,
  no policy override, and no timeout that turns into approval.
- **No duplicate open gate.** While a `pending` or unexpired `approved` approval
  exists for the same task, action type and target fingerprint, a new request
  returns `conflict` instead of creating a second one.
- **Expiring and single use.** Default expiry is
  `BRIDGE_APPROVAL_DEFAULT_TTL_HOURS` (24 h); maximum is
  `BRIDGE_APPROVAL_MAX_TTL_HOURS` (168 h). `denied` and `expired` are terminal.
  An `approved` record becomes `consumed` at most once, by an `admin` or
  `approver` recording the outcome against the same target fingerprint.
- **Recorded, not executed.** The bridge does not run the commit, merge or deploy.
  The human or process performing the action checks the approval out of band, then
  records consumption with evidence (`outcome` `executed` or `failed`,
  `evidence_ref`, optional `result_commit_sha`).
- **Audited.** Request, decision, expiry and consumption each append an audit
  entry with the acting principal.

Approval statuses: `pending`, `approved`, `denied`, `expired`, `consumed`.

## Persistence design

PostgreSQL 16 (matching SENTINEL's compose image) in a dedicated database
`sentinel_bridge`. All timestamps are `timestamptz` in UTC. All primary keys are
UUIDv7-style sortable UUIDs generated by the service, except append-only ledgers
which may use bigserial. Every table is bridge-owned; there are no foreign keys to
SENTINEL tables.

### Tables

| Table | Purpose | Key columns and constraints |
|---|---|---|
| `channels` | Two fixed channels | `channel_key` PK (`m16`, `m17`), `agent_key` unique FK, `created_at` |
| `agents` | Agent registry and heartbeat | `agent_key` PK (`m16`, `m17`), `channel_key` unique FK, `display_name`, `last_seen_at`, `created_at` |
| `principals` | Identity for every caller | `id` UUID PK, `principal_key` unique (`agent:m16`, `agent:m17`, `coordinator`, admin/approver operator ids), `role` (`m16_agent`, `m17_agent`, `coordinator`, `admin`, `approver`), `display_name`, `disabled_at`, `created_at` |
| `credentials` | Hashed bearer credentials | `id` UUID PK, `key_id` unique, `principal_id` FK, `credential_type` (`agent_bearer`, `admin_bearer`, `approver_bearer`, `oauth_access`), `family_id` nullable (set for `oauth_access` only; links the access token to its OAuth refresh-token family), `token_hash` (HMAC-SHA-256), `issuer`, `audience`, `scopes` (set for `oauth_access`, null otherwise), `expires_at`, `revoked_at` (a future timestamp means "effective revocation at that time", used for rotation overlap), `last_used_at`, `rotated_from`, `replaced_by`, `created_by`, `created_at`; index `(principal_id, credential_type)`; at most two active agent credentials per principal during a rotation overlap window |
| `oauth_clients` | Pre-registered ChatGPT client | `client_id` PK, `client_secret_hash` nullable (public PKCE client), `redirect_uris` (allowlist), `grant_types`, `scopes`, `disabled_at`, `created_at` |
| `oauth_authorization_codes` | Short-lived auth codes | `code_hash` PK, `client_id`, `principal_id`, `redirect_uri`, `code_challenge`, `scopes`, `family_id` (new ID per successful consent, carried to its tokens), `expires_at`, `consumed_at` |
| `oauth_refresh_tokens` | Rotating refresh tokens | `id`, `token_hash` unique, `family_id` (shared by every rotation of one authorization), `principal_id`, `client_id`, `scopes`, `expires_at`, `revoked_at`, `replaced_by`, `created_at`; index `(family_id)` |
| `oauth_consent_codes` | One-time human pairing for coordinator consent | `code_hash` PK, `principal_id`, `failed_attempts` int (invalidates the code at `BRIDGE_OAUTH_PAIRING_MAX_ATTEMPTS`), `expires_at`, `consumed_at`, `created_at` |
| `tasks` | Tasks and current state | `id` UUID PK, `channel_key` FK, `title`, `description`, `acceptance_criteria`, `priority` smallint 0–100, `status`, `assigned_agent_key` nullable, `version` int (optimistic lock), timestamps (`created_at`, `updated_at`, `assigned_at`, `started_at`, `review_requested_at`, `completed_at`), `created_by_principal_id`; checks: `assigned`/`in_progress`/`review`/`completed` require matching assignee, `pending` has none; partial unique index on `(assigned_agent_key) WHERE status IN ('in_progress', 'review')`; index `(channel_key, status, priority DESC, created_at)` |
| `task_events` | Append-only lifecycle and task-event ledger | `id` bigserial PK, `task_id` FK, `event_type`, `from_status`, `to_status` nullable, `actor_principal_id`, `actor_role`, `reason`, `payload` jsonb (bounded, redacted), `created_at`; no update or delete grants for the app role |
| `progress_reports` | Append-only progress entries | `id` UUID PK, `task_id` FK, `agent_key`, `sequence` int, `summary`, `percent` 0–100 nullable, `branch`, `commit_sha`, `files_touched` jsonb, `tests_run`, `next_step`, `created_at`; unique `(task_id, sequence)`; sequence assigned server-side per task, monotonic |
| `test_results` | Append-only test run records | `id` UUID PK, `task_id` FK, `agent_key`, `command`, `result` (`passed`, `failed`, `error`), `exit_code`, counts (`tests_total`, `tests_passed`, `tests_failed`, `tests_skipped`, `tests_errors`), `duration_seconds`, `commit_sha`, `log_excerpt` (≤ 4000 chars, redacted), `artifact_refs` jsonb, `created_at` |
| `blockers` | Blockers and resolution | `id` UUID PK, `task_id` FK, `agent_key`, `severity`, `needs`, `summary`, `details`, `status` (`open`, `resolved`), `resolved_by`, `resolved_at`, `resolution_note`, `created_at`, `updated_at`; multiple distinct open blockers per task are allowed; index `(task_id, status)` |
| `reviews` | Review requests and decisions | `id` UUID PK, `task_id` FK, `requested_by_principal_id`, `submitted_by_agent_key`, `summary`, `repository`, `branch`, `commit_sha`, `files` jsonb, `status` (`requested`, `approved`, `changes_requested`), `decided_by`, `decided_at`, `decision_note`, `created_at`; partial unique index on `task_id` where `status = 'requested'` |
| `approvals` | Single-use approval gates | `id` UUID PK, `task_id` FK, `requested_by_principal_id`, `agent_key`, `action_type` (`git_commit`, `git_merge`, `deploy`), target columns (`repository`, `branch`, `target_branch`, `environment`, `commit_sha`), `justification`, `plan_summary`, `target_fingerprint`, `fingerprint_key_version` (key version that computed it), `review_id` nullable FK, `prior_approval_id` nullable FK, `status` (`pending`, `approved`, `denied`, `expired`, `consumed`), `expires_at`, `decided_by`, `decided_at`, `decision_note`, `consumed_at`, `consumed_by`, `consumption_outcome`, `consumption_evidence`, `consumed_result_commit_sha`, `created_at`, `updated_at`; check: `decided_by` is never the requester; partial index on `(status, expires_at)` |
| `idempotency_records` | Replay protection | PK `(principal_id, tool_name, idempotency_key)`, `request_hash`, `response_status`, `response_body` jsonb, `created_at`, `expires_at` |
| `audit_log` | Append-only, hash-chained audit | `id` bigserial PK, `occurred_at`, `request_id`, `principal_id`, `principal_role`, `surface` (`mcp`, `admin`, `oauth`, `system`), `action`, `channel_key`, `task_id`, `resource_type`, `resource_id`, `outcome`, `details` jsonb (redacted), `prev_hash`, `entry_hash`, `key_version` (version of `BRIDGE_AUDIT_HMAC_KEY` that signed this row); app role has INSERT and SELECT only |

### Migration ownership

- Bridge migrations live in `agent-bridge/alembic/` with their own `alembic.ini`
  and `version_locations`. They do not reference any SENTINEL Alembic revision and
  are never chained to the backend migration head.
- `/health/ready` compares the database's `alembic_version` with the head revision
  packaged in the bridge image and reports `not_ready` (HTTP 503) on mismatch.
- Seeds: the two channels, two agents and an initial `admin` principal are created
  by an explicit bootstrap command; no default password or pre-set token exists.

### Data limits and retention

| Data | Limit / retention |
|---|---|
| Tool arguments (JSON) | 32 KiB per call (`BRIDGE_MAX_TOOL_ARGUMENT_BYTES`); HTTP request body cap 64 KiB at proxy |
| String fields | Title 200, summary (progress/review) 2 000, blocker summary 500, details/justification/plan 4 000, log excerpt 4 000, identifiers/paths 500; arrays: `files_touched` / `files` ≤ 50 items, `artifact_refs` ≤ 20 items. The [API contract](api-contract.md#7-limits-and-validation) is normative if these differ |
| Progress reports / test results / events / reviews / approvals | Retained for the life of the database; never updated after write except approval/review status transitions; no agent-facing delete |
| Idempotency records | 168 h (`BRIDGE_IDEMPOTENCY_RETENTION_HOURS`), purged by a controlled admin task, not an in-process scheduler |
| Authorization codes | 5 min; single use |
| Access tokens | 15 min (`BRIDGE_OAUTH_ACCESS_TOKEN_TTL_SECONDS`) |
| Refresh tokens | 30 days (`BRIDGE_OAUTH_REFRESH_TOKEN_TTL_DAYS`), rotated on use |
| Audit log | 365 days default (`BRIDGE_AUDIT_RETENTION_DAYS`); hash chain retained; archival via database backup |
| Backups | Daily database backup with 14-day retention, encrypted at rest; restore is tested quarterly |
| No raw code or secrets | The bridge stores commit SHAs, branch names, paths and bounded summaries only; never diffs, repository contents, tokens or environment values |

## Idempotency and concurrency

- All six mutating MCP tools require a caller-supplied `idempotency_key`
  (`8–160` characters, `[A-Za-z0-9_.:-]+`). The same principal + tool + key with a
  byte-identical canonical request returns the stored response without reapplying
  the mutation. The same key with a different request returns `idempotency_conflict`.
- Idempotency rows are written in the same transaction as the domain mutation.
- Task transitions lock the task row; `get_next_task` uses `FOR UPDATE SKIP LOCKED`
  so two concurrent claims return different tasks or one task and one `null`.
- `tasks.version` increments on every accepted task-scoped event (state change,
  progress report, test result, blocker attach or resolution, review/approval
  link) for optimistic checks at the repository boundary.
- Approval decisions and consumption lock the approval row; a second decision on a
  terminal approval returns `invalid_transition`; consuming an expired approval
  returns `approval_expired` and transitions it to `expired`.
- A per-credential in-memory rate limiter (default 120 requests/minute) is the
  application baseline; shared limits belong at the reverse proxy because the
  in-memory limiter is per instance. This mirrors the SENTINEL middleware note.
  The unauthenticated OAuth pairing routes are covered at the proxy by the
  per-source-address limits in the configuration table, returning `429` with
  `Retry-After`.

## Health and readiness

Both endpoints are unauthenticated and must be reachable only from the internal
network/container healthcheck, never through the public proxy route.

| Endpoint | Purpose | Response |
|---|---|---|
| `GET /health` | Liveness only; does not touch the database | `200 {"status":"ok","service":"sentinel-agent-bridge","version":"<version>","timestamp":"<ISO-8601 UTC>"}` |
| `GET /health/ready` | Readiness: database reachable and schema at expected revision | `200 {"status":"ready","checks":{"database":{"status":"ok"},"schema":{"status":"ok","current_revision":"<rev>","expected_revision":"<rev>"}},"timestamp":"…"}` or `503 {"status":"not_ready","checks":{…},"timestamp":"…"}` |

Neither endpoint returns connection strings, stack traces, token data or database
error text; failures report a generic check status and log details internally.

## Deployment topology

```text
Internet / ChatGPT / agents / operators
              │  HTTPS (TLS 1.2+)
              ▼
   Reverse proxy (TLS, body limit, rate limits, streaming)
       │                    │
       │ /mcp, /oauth/*     │ /admin/v1
       ▼                    ▼
   sentinel-agent-bridge (private network, port 8081)
              │  PostgreSQL 5432 (private)
              ▼
   bridge Postgres database: sentinel_bridge
```

- One bridge instance in the initial deployment; the data model and row locking
  allow later horizontal scaling, with rate limiting moved to the proxy.
- The reverse proxy disables response buffering/caching for `/mcp` so streamed
  MCP responses work, forwards `Authorization` unchanged, strips client-supplied
  `X-Forwarded-*` except its own, and never logs headers.
- `/health` and `/health/ready` are exposed only on the internal port/network.
- The bridge container runs as a non-root user with a read-only root filesystem;
  it needs no writable volumes.
- Database migrations run as a separate one-shot command with the migrator role,
  never from the serving process.

### External ChatGPT connectivity

Current OpenAI documentation (retrieved for this design on 2027-01-01) states
that ChatGPT custom MCP servers are reachable at a public HTTPS endpoint using
Streamable HTTP (SSE also listed as supported), or through OpenAI's Secure MCP
Tunnel for private servers; authentication can be OAuth, no authentication, or a
mixed mode; when OAuth is used, ChatGPT attaches the access token as
`Authorization: Bearer …` and the MCP server must perform full token validation,
including signature/issuer/audience/expiry/scope checks. The bridge therefore:

- serves MCP at `https://<bridge-host>/mcp` (public HTTPS or tunnel target);
- serves OAuth discovery metadata at
  `/.well-known/oauth-authorization-server` and
  `/.well-known/oauth-protected-resource`, plus authorization, token and
  revocation endpoints (see the [API contract](api-contract.md));
- validates every OAuth access token on every `/mcp` request and never trusts a
  token without resolving it to a live, non-revoked `coordinator` principal and
  the required scope;
- offers a pre-registered OAuth client with PKCE S256; DCR is disabled by default;
- requires no inbound callback into the bridge (the callback goes to ChatGPT);
- keeps all SENTINEL services private and untouched.

None of the live ChatGPT connectivity (reachability, tunnel or public DNS/TLS,
OAuth flow, tool discovery) has been verified yet; that is the first Phase 1
gate. Reference URLs:
[Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server),
[Connect and test your plugin](https://developers.openai.com/plugins/deploy/connect-chatgpt),
[Build an MCP server](https://developers.openai.com/plugins/build/mcp-server).

### Configuration names (planned, names only)

All bridge configuration uses the `BRIDGE_` prefix and is supplied by environment
or secret store, never committed:

| Variable | Default | Purpose |
|---|---|---|
| `BRIDGE_ENV` | `development` | Environment label |
| `BRIDGE_DATABASE_URL` | none (required) | Bridge-only Postgres DSN (`postgresql+psycopg://…/sentinel_bridge`) |
| `BRIDGE_TOKEN_PEPPER` | none (required) | Server-side key for HMAC-SHA-256 token hashing |
| `BRIDGE_AUDIT_HMAC_KEY` | none (required) | Active key for the audit hash chain only; never used for approval fingerprints |
| `BRIDGE_AUDIT_HMAC_KEY_VERSION` | `1` | Label (`[A-Za-z0-9._-]{1,32}`) recorded on each audit row and used to select the verification key |
| `BRIDGE_AUDIT_HMAC_PREVIOUS_KEYS` | none | JSON object `{version: key}` of retired audit keys kept to verify existing audit rows |
| `BRIDGE_APPROVAL_FINGERPRINT_KEY` | none (required) | Active key for approval target fingerprints only; never the audit key |
| `BRIDGE_APPROVAL_FINGERPRINT_KEY_VERSION` | `1` | Label recorded on each approval row and used to select the verification key |
| `BRIDGE_APPROVAL_FINGERPRINT_PREVIOUS_KEYS` | none | JSON object `{version: key}` of retired fingerprint keys kept while approvals reference them |
| `BRIDGE_PUBLIC_BASE_URL` | none (required in production) | External HTTPS origin used in OAuth metadata |
| `BRIDGE_OAUTH_CLIENT_ID` | none | Pre-registered client id for the ChatGPT connector |
| `BRIDGE_OAUTH_CLIENT_SECRET_HASH` | none | Hash of the client secret (public PKCE client may omit) |
| `BRIDGE_OAUTH_REDIRECT_URIS` | none | Comma-separated allowlist of registered redirect URIs |
| `BRIDGE_OAUTH_ACCESS_TOKEN_TTL_SECONDS` | `900` | OAuth access token lifetime |
| `BRIDGE_OAUTH_REFRESH_TOKEN_TTL_DAYS` | `30` | Refresh token lifetime |
| `BRIDGE_OAUTH_PAIRING_MAX_ATTEMPTS` | `5` | Failed pairing-code submissions that invalidate one consent code |
| `BRIDGE_OAUTH_PAIRING_RATE_LIMIT_PER_15_MIN` | `10` | Per-source-address pairing submissions (`POST /oauth/authorize`) per 15 minutes, enforced at the proxy |
| `BRIDGE_OAUTH_AUTHORIZE_RATE_LIMIT_PER_MINUTE` | `60` | Per-source-address requests to `/oauth/authorize` (GET or POST) per minute, enforced at the proxy |
| `BRIDGE_APPROVAL_DEFAULT_TTL_HOURS` | `24` | Approval expiry when requested |
| `BRIDGE_APPROVAL_MAX_TTL_HOURS` | `168` | Hard maximum approval lifetime |
| `BRIDGE_AGENT_OFFLINE_AFTER_SECONDS` | `300` | Heartbeat staleness threshold |
| `BRIDGE_IDEMPOTENCY_RETENTION_HOURS` | `168` | Idempotency record retention |
| `BRIDGE_AUDIT_RETENTION_DAYS` | `365` | Audit retention |
| `BRIDGE_RATE_LIMIT_PER_MINUTE` | `120` | Per-credential application rate limit |
| `BRIDGE_MAX_TOOL_ARGUMENT_BYTES` | `32768` | MCP tool argument size cap |

The "source address" for the OAuth limits is the client address observed by the
reverse proxy. The proxy strips any client-supplied forwarding headers and passes
the observed address in a single trusted header; the bridge never derives it from
`X-Forwarded-For` as sent by a client. See
[Key separation and rotation](security-model.md#key-separation-and-rotation) for
how the three HMAC keys are kept apart and rotated.

## Architecture decisions

| ID | Decision | Reason | Alternative rejected |
|---|---|---|---|
| AD-01 | Separate service, package, database, migration chain and compose file under `agent-bridge/` | Zero risk to SENTINEL data and deploy; clean ownership; bridge can be stopped without affecting SENTINEL | Adding routes/models to the SENTINEL backend (couples an external LLM surface to production systems) |
| AD-02 | MCP over Streamable HTTP at `/mcp`; no stdio transport in production | Required for remote ChatGPT connectivity and for two agents to connect independently | stdio (one local client only); SSE-only legacy transport |
| AD-03 | Two auth mechanisms behind one principal model: static per-agent bearer tokens and OAuth 2.1 (PKCE S256, pre-registered client) for coordinator; operator bearer tokens for humans | Agents are machine clients that can hold a secret; ChatGPT OAuth is the documented connector path; all resolve to the same role/channel checks | Shared API key for all agents; API key in ChatGPT connector; trusting the token without server-side validation |
| AD-04 | Two surfaces: `/mcp` for the seven agent/coordinator tools and `/admin/v1` for human-only workflow decisions | Keeps high-impact decisions off the LLM tool surface; simple to test and reason about | Exposing approve/assign tools to agents or the coordinator |
| AD-05 | Task authoring, assignment, review decisions, blocker resolution, approval decisions and consumption are on the human control plane, not MCP | The required seven-tool list has no authoring/decision tool; human gate is required for commits, merges, deploys | Letting the coordinator assign or approve via MCP (would violate the human approval requirement) |
| AD-06 | Bridge records and gates; it never executes git, merge, deploy or shell actions | Removes the highest-impact failure mode; satisfies "never auto-commits, pushes or deploys" | A bridge that runs git/deploy (would need repository and deploy credentials and a sandbox) |
| AD-07 | Human-only, single-use, expiring, target-bound approvals; `approver` role only, requester ≠ decider | Explicit, auditable authorisation for every commit/merge/deploy | Policy auto-approval; coordinator approval; approval detached from target |
| AD-08 | Channels `m16` and `m17` enforced by both role matrix and per-resource channel predicate; cross-channel task IDs return the same `task_not_found` as missing IDs | Prevent cross-agent access and ID enumeration; one code path to test | Separate databases per agent (more ops, shared coordinator view harder) |
| AD-09 | Idempotency keys on all six mutating tools, including `get_next_task` | Agents and MCP clients retry; claiming and submissions must not duplicate | Idempotency only on "writes" (double-claim risk on retries) |
| AD-10 | Errors use the SENTINEL envelope `{"error":{"code","message","details"}}` plus `request_id`, inside MCP tool results with `isError: true`; transport-level auth/rate errors use HTTP status codes | Consistent with existing platform conventions and JSON-RPC semantics | Ad-hoc error strings |
| AD-11 | Append-only `task_events` and hash-chained `audit_log`; secrets never logged and log records redacted | Repudiation evidence and credential safety | Mutable status rows with no history |
| AD-12 | Read-only `coordinator` role; no coordinator write tools in v1 | ChatGPT observes both agents; all writes to workflow state are made by the owning agent or a human | Giving an LLM write tools over task state and approvals |

## Risks and trade-offs

| Risk | Mitigation |
|---|---|
| ChatGPT cannot reach or authenticate to the deployment as designed | Phase 1 connectivity gate before build-out; fallback is OpenAI Secure MCP Tunnel or an adjusted OAuth client mode; bridge keeps auth behind a single principal resolver |
| MCP SDK behavior differs for Streamable HTTP, structured output or tool annotations | Spike and pin SDK version in Phase 1; contract tests call the real transport |
| Agents hold long-lived bearer tokens | One credential per agent, encrypted transport only, hashed at rest, rotation and revocation endpoints, last-used tracking, rate limits; short-lived agent tokens are an open question in the roadmap |
| Human bottleneck on reviews and approvals | Explicit by design; status view lists pending items; expiry prevents stale approvals; no silent auto-approval |
| Two-agent work collides on the same files or branch | Out of bridge scope in v1: one channel per agent, both may target the same repository in task targets; operators assign non-overlapping tasks. A conflict/claim feature is future work |
| In-memory rate limiter is per instance | Single instance initially; ingress-level limiter required when scaled out |
| Bridge database lost | Bridge state is reconstructable from task history only partially; daily encrypted backups with tested restore |
| Prompt injection through task text or agent submissions | Treat all stored text as untrusted data; no tool evaluates or executes it; output is JSON data only; no tool fetches URLs |
| Public endpoint exposure | Minimal surface, reverse proxy hardening, health endpoints internal only, separate database/role, no SENTINEL reachability from bridge network |

## Open architecture questions for Phase 1

1. Will the ChatGPT connection use a public HTTPS endpoint or a Secure MCP
   Tunnel, and who owns the DNS/certificate/proxy?
2. Which MCP protocol version and Python SDK version will be pinned, and does it
   support structured tool output and annotations required by the contract?
3. Will M16 and M17 run as persistent agents able to store one bearer token
   securely, or do they need short-lived per-run tokens?
4. Should the coordinator get write tools later (for example task authoring), or
   remain read-only permanently?
5. Is one human approver sufficient, or must production deploys require two
   distinct approvers?
