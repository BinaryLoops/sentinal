# SENTINEL Agent Communication Bridge

Status: **Phase 2 signed off 2027-01-01 — agent communication complete and
verified; not deployable yet.**
The design documents in `docs/` are approved (Phase 0). The implementation under
`src/agent_bridge/` now covers Phase 1 (transport, authentication, discovery)
and Phase 2 (the seven agent tools, idempotency, audit). OAuth, the admin
control plane and rate limiting remain later phases. No deployment file,
reverse proxy configuration, lockfile or operator CLI exists in this directory.

## Current implementation state

Implemented (with code under `src/agent_bridge/`):

- configuration loader for every `BRIDGE_*` variable in the architecture table,
  with fail-closed validation and secret-safe errors (`config.py`);
- bridge-owned SQLAlchemy models and the initial Alembic migration for the 17
  tables in the architecture persistence design (`db/`, `alembic/`);
- `GET /health` (liveness) and `GET /health/ready` (database reachability plus
  `alembic_version` comparison), matching the API contract (`health.py`);
- HTTP middleware for request ids, body-size limit, error envelope and the
  `/mcp` and `/admin/v1` surfaces (`middleware.py`, `errors.py`);
- bearer credential parsing and HMAC-SHA-256 verification for agent, admin and
  approver credentials, plus OAuth access-token verification against the
  bridge database (`auth/principals.py`, `auth/tokens.py`);
- credential provisioning helpers that are **not** reachable over HTTP
  (`auth/provisioning.py`);
- role, credential-type and surface policy, and pre-dispatch authorization of
  MCP payloads including agent channel scope (`auth/policy.py`, `guard.py`);
- hash-chained, HMAC-protected audit log writer and verifier (`audit/chain.py`);
- structured JSON logging with secret redaction (`logging.py`);
- MCP Streamable HTTP transport and session manager on `/mcp` with
  role-filtered `tools/list` (`mcp_server.py`); the seven tool schemas and role
  matrix are defined in `tools/registry.py`;
- UUIDv7 identifier helper returning time-ordered identifiers with RFC 9562
  version and variant bits (`db/base.py`).

Not implemented yet:

- the OAuth 2.1 authorization server (`/oauth/*`, `/.well-known/*`), pairing-code
  consent flow, refresh-token rotation and family revocation;
- the human control plane (`/admin/v1`): every admin route answers `404
  not_found` for now;
- per-credential rate limiting (`429` with `Retry-After`) and schema/retention
  jobs (idempotency records are enforced per tool call since Phase 2);
- database roles/grants: the migration creates tables but no separate bridge
  application role with restricted privileges on `audit_log`;
- tests for authentication, middleware limits and the MCP transport; Phase 2
  added `tests/test_phase2_tools.py` (claiming, lifecycle transitions, test
  guards, approvals, status scoping, cross-agent denial, idempotency, audit
  chain). Existing tests cover UUIDv7 (`tests/test_db_base.py`) and the two
  health endpoints (`tests/test_health.py`).
  The suite needs a reachable PostgreSQL scratch database
  (`BRIDGE_TEST_DATABASE_URL`, default
  `postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_bridge_test`);
- deployment files (`docker-compose.yml`, proxy configuration) and the operator
  CLI.

## What it is

The Agent Communication Bridge is a small, isolated MCP (Model Context Protocol)
service that lets ChatGPT coordinate two independent coding agents — **M16** and
**M17** — working on the SENTINEL repository:

- each agent works in its own logical **channel** and has its own credential;
- tasks move through a fixed lifecycle and every progress report, test result,
  blocker, review request and approval request is recorded;
- ChatGPT gets a read-only view of both agents through `get_agent_status`;
- commits, merges and deployments are blocked until a **human approver** records an
  explicit approval for a specific action, target, repository and commit;
- the bridge never runs git, never deploys, never edits the SENTINEL backend,
  frontend or database, and never executes work on the agents' behalf.

It is for the SENTINEL maintainers and operators who run the two coding agents and
want ChatGPT to see their state without giving an LLM write access to git, CI or
production.

## Who should read what

| Document | Question it answers |
|---|---|
| [docs/architecture.md](docs/architecture.md) | What are the components, lifecycle, storage, isolation boundaries and decided architecture choices? |
| [docs/security-model.md](docs/security-model.md) | Who is allowed to call what, how credentials work, how cross-agent access is rejected, how approvals and logging are secured? |
| [docs/api-contract.md](docs/api-contract.md) | What are the exact MCP tools, inputs, outputs, errors, admin endpoints and health endpoints? |
| [docs/implementation-roadmap.md](docs/implementation-roadmap.md) | In what order is this built, what must be verified first, and how is each phase tested? |

## The seven MCP tools

| Tool | Called by | Purpose |
|---|---|---|
| `get_agent_status` | M16 agent (own), M17 agent (own), coordinator (both) | Read agent state, current task, blockers, pending reviews and approvals |
| `get_next_task` | M16 or M17 agent (own channel) | Return the in-progress task or atomically claim the next assigned task |
| `submit_progress` | M16 or M17 agent (own task) | Append a progress report and update the task's latest summary |
| `submit_test_results` | M16 or M17 agent (own task) | Record a structured test run result, including failures |
| `request_code_review` | M16 or M17 agent (own task) | Move the task from `in_progress` to `review` and open a review request |
| `report_blocker` | M16 or M17 agent (own task) | Record an open blocker that needs a human decision or unblocking |
| `request_approval` | M16 or M17 agent (own task) | Request human approval for a specific `git_commit`, `git_merge` or `deploy` action |

Task authoring, task assignment, review decisions, blocker resolution, approval
decisions and credential management are deliberately **not** MCP tools. They live
on a separate human-only control plane (`/admin/v1`) described in the API contract.

## Task lifecycle

```text
pending ──(admin assigns)──► assigned ──(agent get_next_task)──► in_progress
                                                                    │
                                              request_code_review ──┤
                                                                    ▼
                          in_progress ◄──(changes requested)────  review
                                                                    │
                                                          (approved)│
                                                                    ▼
                                                                completed
```

Blockers are tracked beside the lifecycle and never add a sixth state. Approvals
are independent, single-use gates bound to an immutable target; the bridge records
them and never performs the approved action.

## Roles at a glance

- **`m16_agent`** — credential bound to channel `m16` and agent M16.
- **`m17_agent`** — credential bound to channel `m17` and agent M17.
- **`coordinator`** — the ChatGPT connector identity; read-only `get_agent_status`
  across both channels, nothing else.
- **`approver`** — a human; decides code reviews and commit/merge/deploy approvals
  on the control plane. Cannot be an agent or the coordinator.
- **`admin`** — a human operator; creates and assigns tasks, resolves blockers,
  records approval consumption and manages agent credentials (creates, rotates,
  revokes). Cannot approve, and cannot mint human (`admin` or `approver`)
  credentials — those come only from the local bootstrap CLI.

There is no shared credential between M16 and M17. A request that names another
agent or another channel's task is rejected and audited.

## Isolation in one paragraph

The bridge is its own process, its own Python package, its own database and its own
secret set. It does not import `backend/app`, does not read or write any SENTINEL
table, does not use the SENTINEL JWT secret, and needs no outbound network access.
It only exposes an MCP endpoint (`/mcp`), an OAuth 2.1 facade for the coordinator
(`/oauth/*`, `/.well-known/*`), a human control plane (`/admin/v1`) and internal
health endpoints (`/health`, `/health/ready`). It records and gates actions; it
never executes them.

## External connectivity (must be verified in Phase 1)

ChatGPT connects to remote MCP servers over **Streamable HTTP** at a public HTTPS
endpoint, or through OpenAI's Secure MCP Tunnel for private servers. Authentication
can be OAuth, no authentication, or a mix; OAuth access tokens are sent as
`Authorization: Bearer …` and the server must validate them itself.

The design therefore assumes:

- a stable public HTTPS URL ending in `/mcp`, with TLS termination at a reverse
  proxy, **or** a Secure MCP Tunnel if the deployment stays private;
- a bridge-local OAuth 2.1 authorization server for the coordinator connection, with
  PKCE S256 and a pre-registered client (DCR disabled by default);
- per-agent static bearer credentials for M16 and M17 on `/mcp`;
- separate bearer credentials for human `admin` and `approver` principals on
  `/admin/v1`.

None of this has been verified against a live ChatGPT connector yet. That
verification is the first gate of the roadmap and has not been done.

References:
[Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server),
[Connect and test your plugin](https://developers.openai.com/plugins/deploy/connect-chatgpt),
[Build an MCP server](https://developers.openai.com/plugins/build/mcp-server).

## Current layout

```text
agent-bridge/
  README.md
  PLAN.md                   # working plan from the Phase 1 review (not design)
  docs/                     # five approved Phase 0 design documents
  pyproject.toml            # isolated bridge package: agent_bridge, pinned deps
  .env.example              # BRIDGE_* names only, no secrets
  alembic.ini
  alembic/                  # bridge-only migration chain (0001, 0002 deferrable FK)
  src/agent_bridge/
    app.py                  # FastAPI app factory: /health*, /mcp, /admin/v1 (404)
    config.py               # BRIDGE_* settings, fail-closed validation
    errors.py               # error catalogue and bridge.v1 envelope
    guard.py                # pre-dispatch MCP payload authorization
    health.py               # /health and /health/ready
    logging.py              # JSON logging with secret redaction
    middleware.py           # auth resolution, limits, /mcp and /admin/v1 dispatch
    mcp_server.py           # MCP transport, sessions, tools/list, tools/call
    runtime.py              # shared engine/session/logger context
    auth/                   # principals, tokens, policy, provisioning
    audit/                  # hash-chained audit log
    db/                     # SQLAlchemy base, models, session, schema revision
    services/               # Phase 2 domain: tasks, handlers, idempotency, validation
    tools/                  # seven MCP tool schemas and role matrix
  tests/
    conftest.py             # scratch-database settings and migrated app
    test_db_base.py         # UUIDv7 regression tests
    test_health.py          # liveness and readiness tests
```

Not yet present: `domain/` (lifecycle, reviews, blockers, approvals),
`docker-compose.yml`, reverse proxy configuration, operator CLI.

## Repository facts this design starts from

Observed on branch `feature/agent-bridge` at commit `da7d922`:

- The SENTINEL backend is Python 3.11+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL
  and pydantic-settings, with a shared error envelope `{"error": {"code", "message",
  "details"}}`, health endpoints at `/api/health` and `/api/health/ready`, a log
  redaction filter in `backend/app/core/logging.py`, and SHA-256 token hashing plus
  constant-time comparison in `backend/app/core/secrets.py`.
- "Milestone 16" exists only as planning documents under `docs/` (Phase 1
  design, Phase 2 planning and P0 contract freeze; implementation not started).
  The recent execution lease-fencing commits are M6 execution hardening and
  unrelated to this bridge. No M17 code exists on this branch.
  Note: the agent labels M16 and M17 follow this bridge brief; Agent M16 is not
  the Milestone 16 implementation.
- The bridge package pins its own dependencies in `agent-bridge/pyproject.toml`
  (MCP SDK 2.4.1, FastAPI 0.170.9, SQLAlchemy 2.1.10, Alembic 1.20.1, psycopg
  3.3.11, pydantic 2.14.4, pydantic-settings 2.16.4, uvicorn 0.58.0; dev: pytest
  9.2.0, httpx 0.29.0). There is no lockfile; the review ran in a workspace-local
  virtualenv outside the repository.
- Root `docker-compose.yml`, `backend/`, `frontend/` and `docs/` are not modified by
  the bridge work. The bridge is packaged separately under `agent-bridge/`.
  Note: the current worktree does carry one uncommitted change outside
  `agent-bridge/` — two dependency lines added to `backend/pyproject.toml`
  (`python-multipart>=0.0.9`, `pypdf>=5.0`) to fix the existing backend test
  suite. It is unrelated to the bridge design and to these documents.

## Not in scope

- No edits to SENTINEL backend models, migrations, APIs, workers, frontend or root
  compose file.
- No git, CI, deploy or shell execution by the bridge.
- No agent-to-agent direct messaging; all coordination goes through tasks, reviews,
  blockers and approvals.
- No public web UI in the initial scope; humans use the CLI/HTTP control plane.

## Where to go next

Phase 2 (the seven agent tools, idempotency, isolation and audit) is signed off;
see the sign-off section above for the evidence. The remaining roadmap work is
the connected OAuth 2.1 server (`/oauth/*`, `/.well-known/*`), the human control
plane (`/admin/v1`), per-credential rate limiting, deployment files and the
operator CLI. One known deferral is recorded in the roadmap's Phase 3
deliverables: the `/mcp` 401 challenge does not yet carry the
`resource_metadata` and `scope` parameters that the API contract specifies;
they ship together with the OAuth discovery documents.

## Phase 2 sign-off (2027-01-01)

Phase 2 is complete against the Phase 0 architecture, security model, API
contract and roadmap exit gates. Evidence from the sign-off run:

- Full test suite: **49 passed** (`pytest -q`, exit 0) against the scratch
  PostgreSQL database `sentinel_bridge_test`, including four roadmap Phase 4
  exit-gate tests added at sign-off: the full agent-visible lifecycle
  (claim → progress → test results → code review → admin decision → merge
  approval, with the task-event chain asserted), blocked-task reclaim state,
  and two concurrency tests (atomic single claim of one task; same
  idempotency key committing exactly one row from two racing transactions).
- Live HTTP/MCP end-to-end QA (uvicorn + MCP SDK Streamable HTTP client and
  raw JSON-RPC): 15/15 surface checks (health, readiness with schema revision,
  request ids, 401 envelope, wrong-surface 403, CORS refusal, 404 envelope)
  and 22/22 tool checks (tools/list, the 3.5 claim semantics, every mutating
  tool returning real UUIDs, idempotent replay and conflict, task-not-found,
  invalid_input details, unrecorded-commit conflict, agent_scope_denied,
  channel isolation).
- D1 regression proven live: a cross-channel denial over the real dispatcher
  persists exactly one `security.cross_channel_attempt` audit event.
- Byte-compile, Alembic `downgrade base` → `upgrade head` → `alembic check`,
  and `git diff --check`: clean.

Deferred, not silently changed: the `/mcp` 401 `WWW-Authenticate` challenge
sends only `Bearer`; the `resource_metadata` and `scope` parameters from the
API contract are recorded as a Phase 3 OAuth requirement in
`docs/implementation-roadmap.md` and ship with the discovery documents.
