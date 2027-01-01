# Agent Communication Bridge — implementation roadmap

Status: **Phase 0 — design only; consistency-reviewed against the other bridge
documents; no implementation exists.**

Companion documents:

- [Architecture](architecture.md)
- [Security model](security-model.md)
- [API contract](api-contract.md)
- [Bridge README](../README.md)

## How to use this roadmap

Phase 0 produced this design set only. Phases 1–7 below are the implementation
plan; each has deliverables, exit gates and the tests that prove them. A phase is
not complete until every exit gate passes on the final code in that phase. No
phase authorises edits to `backend/`, `frontend/`, the root `docker-compose.yml`
or root `docs/`; all bridge implementation lives under `agent-bridge/` plus a
path-filtered CI workflow for it when CI is addressed in Phase 6.

Observed starting facts (branch `feature/agent-bridge`, commit `da7d922`):

- The repository has no MCP dependency, no bridge package, no `agent-bridge/`
  code and no virtualenv at inspection time. System Python is 3.11.2, Node
  24.22.3.
- Milestone 16 is documentation only on this branch; no M16 code exists. No M17
  document or code exists.
- SENTINEL conventions to mirror, not import: FastAPI, pydantic-settings, SQLAlchemy
  2, Alembic, PostgreSQL, the `{"error":{"code","message","details"}}` envelope,
  `/api/health` and `/api/health/ready`, log redaction in
  `backend/app/core/logging.py`, token hashing in `backend/app/core/secrets.py`.
- External ChatGPT MCP connectivity has **not** been verified in Phase 0; the
  documented requirements (public HTTPS or Secure MCP Tunnel, Streamable HTTP,
  OAuth or no auth) are the design assumption tested in Phase 1.

## Decisions already fixed (do not reopen without a new Phase 0 update)

| Decision | Value |
|---|---|
| Service boundary | Separate package, process, database, migration chain and secrets under `agent-bridge/` (AD-01) |
| Transport | MCP over Streamable HTTP at `/mcp`; tools only (AD-02) |
| Auth | Per-agent static bearer credentials; OAuth 2.1 + PKCE S256 with a pre-registered client for coordinator; operator bearer credentials for humans (AD-03) |
| Surfaces | `/mcp` (seven tools), `/admin/v1` (human control plane), `/oauth/*` + `/.well-known/*`, internal `/health*` (AD-04) |
| Execution | Record and gate only; no git, merge, deploy, shell or external calls (AD-06) |
| Approvals | Human `approver` only, target-bound fingerprint, expiring, single-use, separation of duties (AD-07) |
| Channels | `m16` and `m17`; cross-channel access returns uniform `task_not_found` and is audited (AD-08) |
| Contract version | `bridge.v1`, errors `{"error":{"code","message","details","request_id"}}` (AD-10) |
| Tools | Exactly `get_agent_status`, `get_next_task`, `submit_progress`, `submit_test_results`, `request_code_review`, `report_blocker`, `request_approval` |

## Open questions and recommended defaults

These are decided by the project owner; Phase 1 starts with them listed, not
silently assumed. Recommended defaults are those used elsewhere in this design.

| # | Question | Recommended default | Impact if different |
|---|---|---|---|
| Q1 | Public HTTPS endpoint or OpenAI Secure MCP Tunnel for ChatGPT? | Public HTTPS `https://<bridge-host>/mcp` behind a reverse proxy, with `/admin/v1` restricted to the operator network | Tunnel changes the edge deployment and acceptance steps; bridge code and auth stay the same |
| Q2 | Who owns DNS, certificate and reverse proxy? | Existing infrastructure owner provisions a subdomain and proxy route; bridge repo ships example proxy config | Blocks Phase 1 external reachability gate |
| Q3 | Long-lived rotating agent tokens or short-lived per-run tokens? | Long-lived rotating bearer per agent with 4 h rotation overlap and immediate revocation | Short-lived tokens add an issuer step (out of scope in v1 contract) |
| Q4 | One human approver or two distinct approvers for production deploys? | One approver in v1; documented as a known limitation | Two-approver rule changes approvals schema (decision count) and contract |
| Q5 | Is coordinator permanently read-only? | Yes in v1; no coordinator write tools | Adding write tools requires a new contract section and threat review |
| Q6 | Is the existing Postgres server reused with a new database, or a separate instance? | New database `sentinel_bridge` and roles on the existing managed Postgres if available; otherwise a bridge-only container in `agent-bridge/docker-compose.yml` | Separate instance adds ops cost only |
| Q7 | MCP protocol revision and Python SDK version | Pin the latest stable revision supported by the official Python SDK that passes the Phase 1 gate | Affects annotations, structured content, header handling; contained in adapter |
| Q8 | How does CI block a production deploy that has no `approved` approval? | Bridge records and gates; a CI check that queries the admin API for a matching `approved`/`consumed` approval runs before any production deploy, and fails closed when the bridge is unreachable | Without it, approval is advisory: a human with deploy rights can bypass it. Not implemented in Phase 0; see `security-model.md` open security decisions |
| Q9 | How is a `git_commit` approval bound to the actual commit content? | Short TTL for `git_commit` (recommended 1 h, not the 168 h maximum) plus a fingerprint binding to the staged diff hash, to be confirmed before Phase 5 | Until decided, an approved "commit to branch X" covers any content pushed to that branch in the window |
| Q10 | Agent credential rotation cadence, expiry and revocation drill | Rotate on a fixed schedule (recommended every 90 days, overlap 4 h) with immediate revocation on suspicion; decide before external exposure | Longer or never-rotated static tokens widen the impact of a leaked agent token |
| Q11 | Is MFA required for operator and approver credentials? | Require MFA at the SSO/VPN edge in front of `/admin/v1`; the bearer credential alone is single factor | Plain bearer tokens over the operator network are single factor; risk is contained to `/admin/v1` |

## Phase 1 — Connectivity and MCP compatibility gate

Goal: prove an external MCP client (OpenAI ChatGPT custom connector in developer
mode, plus an MCP Inspector or scripted client) can reach and authenticate to a
minimal bridge endpoint before the full service is built on that assumption.

Tasks:

1. Provision or confirm the public HTTPS endpoint (or Secure MCP Tunnel) and the
   reverse proxy route for `/mcp`, `/oauth/*`, `/.well-known/*` during the spike;
   confirm `/health*` and `/admin/v1` are not public.
2. Build a throwaway spike (not merged as production code, or removed after the
   gate) using the official Python MCP SDK over Streamable HTTP with one tool
   (`get_agent_status` stub) and:
   - a static bearer credential path for an agent client;
   - a minimal OAuth 2.1 authorization code + PKCE S256 flow with a
     pre-registered client and consent page, verifying that ChatGPT attaches the
     access token as `Authorization: Bearer …` on `/mcp`.
3. Connect the ChatGPT custom connector in developer mode (or Secure MCP Tunnel
   if Q1 chooses it); record what the connector supports in practice:
   - MCP protocol revision negotiated and whether `structuredContent` /
     `outputSchema` and tool annotations are accepted;
   - OAuth discovery (`/.well-known/oauth-protected-resource`,
     `/.well-known/oauth-authorization-server`), redirect URI allowlist, whether
     `client_secret_basic`, `client_secret_post` or public PKCE client works;
   - `tools/list` filtering by role and `tools/call` with `isError` results;
   - request/response timeouts, SSE vs JSON response handling, header forwarding.
4. Pin the Python SDK version and MCP protocol revision; record the dependency
   set in this roadmap's Phase 2 notes or a short addendum in this document.
5. Confirm no SENTINEL credentials, services or data are used in the spike.

Exit gates:

- A ChatGPT custom connector completes `initialize`, `tools/list` and a
  `tools/call` against the spike over the chosen edge, with the access token
  validated server-side (a request without a token or with a bad token is denied).
- An agent-style client using a static bearer completes the same calls.
- `/admin/v1` and `/health*` are confirmed unreachable from the public edge in the
  spike deployment.
- Pinned SDK/protocol versions and the working OAuth client mode are recorded.
- If the gate cannot pass, the roadmap pauses and the blocker is reported with
  the exact failing step (for example missing DNS record, tunnel credential, or
  connector OAuth incompatibility) before any Phase 2 code is written.

## Phase 2 — Scaffold, configuration, database and migrations

Deliverables:

- `agent-bridge/pyproject.toml` with pinned dependencies (MCP SDK, FastAPI,
  Uvicorn, SQLAlchemy 2, Alembic, psycopg 3, pydantic v2, pydantic-settings;
  dev: pytest, httpx, anyio or pytest-asyncio as the SDK requires), lockfile,
  and Python 3.11+ requirement.
- Package skeleton under `agent-bridge/src/agent_bridge/` with the app factory,
  config loader for the `BRIDGE_*` variables (all names from the architecture
  configuration table), fail-closed production validation for missing or
  placeholder secrets, structured logging with the redaction filter, and the
  health endpoints:
  - `GET /health` returns the liveness document without touching the database;
  - `GET /health/ready` checks `SELECT 1` and compares `alembic_version` with the
    packaged head revision, returning 200 `ready` or 503 `not_ready` without
    leaking DSNs or error text.
- `agent-bridge/alembic.ini` and `agent-bridge/alembic/` with the initial
  migration creating every table in the architecture persistence design
  (`channels`, `agents`, `principals`, `credentials`, `oauth_clients`,
  `oauth_authorization_codes`, `oauth_refresh_tokens`, `oauth_consent_codes`,
  `tasks`, `task_events`, `progress_reports`, `test_results`, `blockers`,
  `reviews`, `approvals`, `idempotency_records`, `audit_log`), plus the seed of
  the two channels and two agents by the bootstrap command. No SENTINEL
  migration is referenced or chained.
- Database roles: `sentinel_bridge_migrator` (DDL) and `sentinel_bridge_app`
  (DML; `INSERT`/`SELECT` only on `audit_log` and `task_events`). Example
  `agent-bridge/docker-compose.yml` with the bridge and its own Postgres
  database, separate from the root compose file; `agent-bridge/.env.example` with
  `BRIDGE_*` keys and placeholder-free documentation comments.
- Bootstrap CLI skeleton (`bridge-admin migrate`, `bootstrap-admin`,
  `bootstrap-approver`) with the token generation/hashing helpers.

Exit gates:

- `bridge-admin migrate` creates the schema on an empty `sentinel_bridge`
  database; running it twice is a no-op; the DB role boundaries are verified by
  attempting an `UPDATE` on `audit_log` with the app role and confirming it is
  refused.
- `/health` returns 200 without a database; `/health/ready` returns 503 when the
  database is down or at a stale revision and 200 when ready; neither response
  contains the DSN, driver text or stack traces.
- Missing `BRIDGE_TOKEN_PEPPER`, `BRIDGE_AUDIT_HMAC_KEY`,
  `BRIDGE_APPROVAL_FINGERPRINT_KEY`, placeholder secrets, or two of those keys
  set to the same value in production mode cause startup to fail.
- Static checks confirm no `from app` import, no SENTINEL env name read, and no
  outbound HTTP client dependency in the bridge package.
- Unit tests: config validation, health responses, redaction filter, token hash
  and constant-time comparison, migration head match.

## Phase 3 — Authentication, authorization and audit foundation

Deliverables:

- Principal and credential model: `sbr_<key_id>_<secret>` generation, HMAC-SHA-256
  with `BRIDGE_TOKEN_PEPPER`, constant-time verification, expiry, revocation and
  rotation with `overlap_hours` (old `revoked_at = now + overlap_hours`).
- Operator bootstrap via CLI only; `/admin/v1/credentials` manages agent
  credentials only (create/rotate/revoke/list metadata); no endpoint can create,
  rotate or revoke `admin`/`approver` credentials.
- OAuth 2.1 authorization server as designed:
  - `/.well-known/oauth-protected-resource`,
    `/.well-known/oauth-authorization-server`;
  - DEFERRED (recorded 2027-01-01, Phase 2 sign-off QA): the `/mcp` 401
    `WWW-Authenticate` challenge currently sends only `Bearer`
    (`middleware.py`); api-contract.md (lines 83-85) also specifies the
    `resource_metadata="..."` and `scope="bridge.status.read"` challenge
    parameters. They are deferred to the OAuth phase and must ship together
    with the `/.well-known/oauth-protected-resource` discovery document and
    the `/oauth/*` endpoints. Verified live in the Phase 2 E2E QA run
    (`curl -i -X POST .../mcp` without credentials →
    `WWW-Authenticate: Bearer` only). Neither the contract nor the
    implementation was changed by this note.
  - `/oauth/authorize` consent form (`GET`, no pairing code accepted) and consent
    submission (`POST`) carrying the pairing code from
    `bridge-admin pair-coordinator`, exact redirect URI allowlist, PKCE S256;
  - `/oauth/token` (authorization code and rotating refresh token), `/oauth/revoke`;
  - `POST /oauth/register` disabled;
  - access token validation on every `/mcp` request: hash, expiry, revocation,
    issuer, audience, principal enabled, role `coordinator`, scope
    `bridge.status.read`.
- Principal resolver for `/mcp` (agent bearer or OAuth) and `/admin/v1` (operator
  bearer); role matrix and surface separation; `tools/list` filtering by role.
- Application-level per-credential rate limiter, enforced in the bridge process
  on `/mcp` and `/admin/v1`: sliding window sized by
  `BRIDGE_RATE_LIMIT_PER_MINUTE` (default 120 requests/minute); exceeding it
  returns `429 rate_limited` with `Retry-After`. The Phase 6 proxy limits are
  additive edge controls, not a substitute for this limiter.
- Request ID handling and the error envelope helper.
- Audit log writer with hash chain (`entry_hash = HMAC-SHA-256(BRIDGE_AUDIT_HMAC_KEY, prev_hash || canonical fields)`), recording `key_version` on every row, append-only repository, redacted
  details, and `bridge-admin audit verify` selecting verification keys by the recorded version.
- Key separation and rotation (see `security-model.md`): independent
  `BRIDGE_AUDIT_HMAC_KEY` and `BRIDGE_APPROVAL_FINGERPRINT_KEY` with version
  labels and previous-key rings; approval fingerprints record
  `fingerprint_key_version`; rotation keeps existing audit rows verifiable and
  existing approvals valid.
- OAuth hardening: refresh-token family tracking (`family_id` on authorization
  codes, refresh tokens and access tokens) with whole-family revocation on reuse;
  pairing codes invalidated after `BRIDGE_OAUTH_PAIRING_MAX_ATTEMPTS` failed
  submissions; per-source-address limits on `/oauth/authorize` enforced at the
  proxy; OAuth consent is submitted by `POST /oauth/authorize` only.

Exit gates (automated tests over the real HTTP transport):

- Valid, missing, malformed, expired, revoked and other-role credentials behave
  as specified in the security checklist (401/403, no resource change).
- Coordinator token gets only `get_agent_status` in `tools/list`, and calling any
  other tool returns `forbidden`.
- Admin/approver credentials are rejected on `/mcp`; agent/coordinator credentials
  are rejected on `/admin/v1`.
- Token rotation keeps the old token working only until `revoked_at`; revocation
  takes effect on the next request; DCR is refused; wrong redirect URI and wrong
  PKCE verifier are refused; reused refresh token is refused.
- The per-credential limiter is enforced in the bridge process: driving one
  credential past `BRIDGE_RATE_LIMIT_PER_MINUTE` returns `429 rate_limited` with
  `Retry-After` while another credential keeps its own budget.
- Admin cannot mint or revoke human credentials (`human_credential_not_manageable`
  / absent endpoints).
- No canary token, pairing code, client secret or pepper value appears in logs,
  audit details, error bodies or API metadata.
- Audit chain verification passes on intact data and fails at the first modified
  or deleted row in a tamper test.

## Phase 4 — MCP tools, lifecycle, isolation and idempotency

Deliverables:

- Tool adapters with exact input schemas from the API contract (`additionalProperties: false`),
  `content` + `structuredContent` result shape, `isError` error envelope, tool
  annotations, and descriptions that mark stored text as untrusted data.
- Tool handlers:
  - `get_agent_status` with role-aware filtering, heartbeat update, derived
    agent state, capped lists, and cross-agent `agent_scope_denied`.
  - `get_next_task` with the three-step selection (resume `in_progress`, return
    `null` with `waiting_review` when a task is in `review`, otherwise atomic
    `FOR UPDATE SKIP LOCKED` claim), partial unique index on active tasks, and
    idempotent replay.
  - `submit_progress` with server-assigned monotonic sequence.
  - `submit_test_results` with count and result consistency validation, count-sum
    test, redaction/truncation of `log_excerpt`.
  - `request_code_review` with commit-matched test guard, open-blocker guard and
    single open review guard.
  - `report_blocker` without a task status change.
  - `request_approval` with action-type field matrix, task-state rules, review
    and prior merge-approval prerequisites, duplicate open gate guard, TTL and
    target fingerprint creation.
- Shared idempotency middleware/service: canonical request hash, stored response,
  replay and `idempotency_conflict`, concurrent duplicate handling.
- Channel-scoped repository helper (`get_task_for_principal`), audit events for
  every accepted and denied call, and cross-channel attempt auditing with
  uniform `task_not_found`.
- Contract tests derived from the API contract: schema fixtures, error catalogue,
  transition matrix (`tool-by-state` table in the contract) and output field
  assertions.

Exit gates:

- Contract tests pass for every tool: valid inputs, boundary lengths, unknown
  fields, malformed identifiers, invalid counts, wrong states, idempotent replay
  and conflicting replay.
- Isolation tests: for every task-scoped tool, M16's credential against an M17
  task returns `task_not_found`, leaves state unchanged and appends one
  `security.cross_channel_attempt` audit entry; M16 `get_agent_status` for M17
  returns `agent_scope_denied`; the coordinator passes no mutating call.
- Concurrency tests: two parallel `get_next_task` calls never return the same
  task; a concurrent duplicate idempotency key applies the mutation once;
  `request_code_review` with two concurrent calls creates one review.
- Full lifecycle test `pending → assigned → in_progress → review → completed` and
  the rework path `review → in_progress → review → completed`, asserting
  `task_events` for each transition.
- Test results: honest failure reporting is stored as `failed`, never as
  `passed`; `request_code_review` refuses when no test result matches the commit.

## Phase 5 — Human control plane and approval gates

Deliverables:

- `/admin/v1` endpoints exactly as in the API contract: tasks create/list/detail/
  assign/unassign, reviews list/decision, blockers list/resolve, approvals
  list/decision/consume, credentials list/create/rotate/revoke, audit list; all
  with role checks, `Idempotency-Key` handling, strict validation and pagination.
- Approval engine: target fingerprint computation/canonicalisation with
  `BRIDGE_APPROVAL_FINGERPRINT_KEY`, recording `fingerprint_key_version` and
  verifying with the key selected by that version, TTL expiry
  (lazy transition to `expired`), decision rules (pending only, approver only,
  decider ≠ requester, fingerprint verification), single-use consumption under row
  lock with supplied target fingerprint verification, `failed` consumption
  semantics.
- Thin operator CLI client for humans (typed commands for tasks, reviews,
  approvals, blockers, credentials, audit) using the same endpoints, plus the
  local commands `pair-coordinator`, `audit verify`, `purge-idempotency`,
  `revoke-operator`.

Exit gates:

- Review decision tests: `approved` completes the task; `changes_requested`
  returns it to `in_progress` and allows a new review; admin and agent roles are
  refused.
- Approval tests: admin cannot decide; agent/coordinator cannot decide; deciding
  an expired approval returns `approval_expired` and persists `expired`; duplicate
  decision returns `invalid_transition`; target mismatch (tampered stored field or
  mismatched consume target) returns `target_fingerprint_mismatch`; second
  consume returns `invalid_transition`; `denied` is terminal; deploy without an
  approved review returns `review_required`, and deploy without a merge approval
  returns `conflict` with `details.reason = "merge_approval_required"`;
  `git_merge` requires an approved review for the same commit.
- Every admin `POST` is idempotent on replay and rejects a changed body with
  `idempotency_conflict`.
- State-machine coverage: every row of the lifecycle and tool-by-state tables is
  exercised for allowed and disallowed states.

## Phase 6 — Hardening, observability, packaging and documentation

Deliverables:

- `agent-bridge/Dockerfile`: multi-stage, pinned base image, non-root user,
  read-only root filesystem, no shell tooling required at runtime, healthcheck
  against `/health`.
- Example reverse proxy configuration in `agent-bridge/deploy/` (for the chosen
  edge from Q1), with TLS, body limit, rate limits, no auth/body logging, no
  buffering/caching on `/mcp`, `/health*` blocked from public routing, and
  `/admin/v1` restricted to the operator network.
- `agent-bridge/docker-compose.yml` (bridge + its own Postgres database) and an
  operator runbook covering: bootstrap admin/approver, mint agent credentials,
  rotate/revoke, pair the coordinator, approve a commit/merge/deploy, audit
  verification, backup/restore, and incident steps (revoke all agent credentials,
  disable OAuth client, rotate pepper with credential re-issue).
- Monitoring signals: structured log examples, alert thresholds for auth failure
  spikes, rate limits, cross-channel attempts, readiness failures, 5xx and audit
  chain verification failure; no secrets in metric labels.
- Dependency and image scanning; exact pins and lockfile committed; no
  post-install scripts from untrusted packages.
- A path-filtered CI workflow for `agent-bridge/`: install from lockfile, lint or
  type check if adopted, run unit/contract/integration tests against a disposable
  Postgres service, build the image, run dependency and secret scanning. Root
  workflows are not modified unless the project owner asks for integration.
- Operator-facing and developer-facing documentation in `agent-bridge/`:
  implementation notes, runbook, and an updated README that keeps the design
  decisions accurate. No documentation of behaviour that is not implemented.

Exit gates:

- Built image runs as non-root with read-only root filesystem and passes the
  healthcheck.
- Example proxy config passes a config test and manual checks: `/health*` and
  `/admin/v1` are unreachable from the public URL, `/mcp` streams without
  buffering, and proxy logs contain no `Authorization` header or query strings.
- CI passes on a clean checkout: tests, scan and image build are green.
- Runbook steps are executed end to end at least once on a disposable
  environment, with outputs captured in the runbook.
- Fail-closed tests pass: production config with any missing or placeholder
  secret refuses to start.

## Phase 7 — Staging deployment, ChatGPT verification and acceptance

Deliverables:

- Staging deployment of the bridge on the chosen edge (Q1/Q2), with its own
  database, secrets and operator credentials.
- Bootstrap of `admin` and `approver` principals, one credential each for M16 and
  M17, and the OAuth client configuration for the ChatGPT connector.
- ChatGPT custom connector configured in developer mode against the staging
  `/mcp`, authorized by a human with a pairing code, and tested in a real chat:
  read status for both agents; confirm no mutating tool is listed or accepted;
  confirm unauthorized or wrong-role calls are refused.
- An end-to-end scripted run with two test agent clients (one for `m16`, one for
  `m17`): admin creates and assigns a task per channel; each agent claims, submits
  progress and tests, reports and resolves a blocker through the control plane,
  requests a commit approval (approved and consumed out of band), commits in a
  disposable test repository or does not execute at all, requests review,
  receives `changes_requested` then `approved`, requests and obtains a merge
  approval, then a deploy approval; verify M16 cannot touch M17's task at every
  step and that the audit chain verifies.
- Acceptance checklist signed off by the owner:
  - [ ] All tools, outputs and errors match `api-contract.md` (`bridge.v1`).
  - [ ] All items in the security verification checklist pass.
  - [ ] Approvals are human-only, target-bound, expiring and single-use; the
        bridge performs no git/merge/deploy action.
  - [ ] M16/M17 isolation holds for every tool and the coordinator is read-only.
  - [ ] Health/readiness work and leak no secrets.
  - [ ] Runbook steps work; backups restore; audit verify passes.
  - [ ] ChatGPT read-only connection works through the chosen edge.
  - [ ] Known limitations are documented: single approver, no CI check of
        approval IDs, no HA, record-and-gate only, no MFA on operator bearer
        tokens, no `git_commit` content binding, no enforced CORS policy beyond
        the proxy default, all as listed in `security-model.md` open security
        decisions.

## Test strategy map

| Layer | What it proves | Where it runs |
|---|---|---|
| Unit | Validation rules, count sums, hashing, fingerprint canonicalisation, state guards, redaction | Phase 2–5, CI |
| Contract | Tool inputs/outputs/errors and admin schemas match `api-contract.md`; `tools/list` per role | Phase 4–5, CI |
| Integration (real HTTP + Postgres) | Auth flows, OAuth, idempotency replay, lifecycle, approvals, audit chain, health | Phase 3–5, CI with disposable Postgres |
| Concurrency | Atomic task claim, duplicate idempotency, single review, single approval decision/consumption | Phase 4–5, CI |
| Security | Cross-agent isolation, role matrix, token leakage canaries, fail-closed config, key separation and rotation (audit and fingerprint keys), per-credential rate limiting, refresh-token family revocation on reuse, pairing-code attempt and per-source-address limits, tamper detection | Phase 3–6, CI |
| Isolation/static | No `from app` imports, no SENTINEL env reads, no outbound HTTP, no exec/subprocess/git calls | Phase 2–6, CI |
| Edge/manual | Proxy routes, streaming, no auth logging, ChatGPT connector behavior | Phase 1, 6, 7 |

Every test that writes uses a disposable database or fixtures; no shared
development or production data is touched.

## Risks to watch during implementation

| Risk | Early signal | Response |
|---|---|---|
| ChatGPT connector does not support the planned OAuth mode or endpoint shape | Phase 1 gate fails | Adjust OAuth client mode or use Secure MCP Tunnel; keep the principal resolver and role model unchanged |
| MCP SDK lacks structured content, annotations or stateless Streamable HTTP behavior assumed here | Phase 1 spike | Update the adapter and, if needed, this contract's versioning notes before Phase 4 |
| Public HTTPS/DNS not available | Phase 1 gate blocked | Switch to Secure MCP Tunnel (Q1) and record the edge in the runbook |
| Scope creep into git/deploy execution | Any request to add git or deploy actions to the bridge | Refuse within this scope; approvals stay record-and-gate; execution stays outside the bridge |
| Credential leakage through proxy or debug logs | Redaction or proxy log tests fail | Block the phase until logs are clean; never weaken the check |
| Human approval fatigue or stale approvals | Pending approval list grows; expired approvals pile up | Status view lists pending items; expiry caps lifetime; approvers re-request rather than extending |
| Doc drift between contract and handlers | Contract tests fail | Update `api-contract.md` first, then handlers, then tests in the same change |

## What Phase 0 deliberately did not do

- No code, tests, dependency manifest, migration, Dockerfile, compose file,
  credential or `.env` file was created.
- No existing SENTINEL file was modified by the Phase 0 design work.
- No external service was configured and no ChatGPT connector was connected.
- No commit, push or pull request was made.
