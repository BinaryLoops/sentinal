# Agent Communication Bridge — security model

Status: **Phase 0 — design only; consistency-reviewed against the other bridge
documents; no implementation exists.**

Companion documents:

- [Architecture](architecture.md)
- [API contract](api-contract.md)
- [Implementation roadmap](implementation-roadmap.md)
- [Bridge README](../README.md)

## Purpose and scope

The bridge holds coordination state for two independent coding agents and gates
commits, merges and deployments behind explicit human approval. This document
defines who can call what, how identities and credentials work, how cross-agent
access is rejected, how approvals are separated from execution, and the minimum
security requirements for a deployment that ChatGPT can reach.

### Security objectives

1. **Agent isolation.** M16 and M17 cannot read or modify each other's tasks,
   progress, test results, blockers, reviews or approvals, and hold separate
   credentials.
2. **Least privilege for the coordinator.** ChatGPT can read status for both
   agents and nothing else. It has no write tool and cannot approve anything.
3. **Human approval for high-impact actions.** `git_commit`, `git_merge` and
   `deploy` each require an explicit, target-bound decision by a human `approver`.
   No agent, the coordinator, or an `admin` can approve them.
4. **Record and gate, never execute.** The bridge performs no git, CI, deploy,
   shell or network action beyond its own database connection.
5. **Tamper-evident history.** Lifecycle events and security-relevant actions are
   append-only and hash-chained.
6. **No credential leakage.** Secrets are hashed at rest, never returned after
   issuance, never logged, and redacted in errors.
7. **Fail closed.** Missing authentication, unknown roles, ambiguous scope,
   expired or revoked credentials, invalid state transitions and missing required
   secrets in production all deny the request.

### Non-goals

- The bridge does not execute or sandbox agent code, and it is not a sandbox for
  the agents themselves.
- It does not judge code quality or run tests; it records the agents' reports
  honestly, including failures.
- It does not store source code, diffs or secrets from the SENTINEL repository.
- It does not authenticate SENTINEL application users, and it does not integrate
  with SENTINEL's JWT, RBAC tables or audit log in v1.
- It does not protect against a compromised host that has the bridge's database
  credentials, application secrets and code. Host hardening and secret custody are
  deployment responsibilities listed below.

## Assets

| Asset | Why it matters |
|---|---|
| Agent and operator credentials, OAuth access/refresh tokens, pairing codes | Impersonation, task manipulation, unauthorised approvals |
| Task state, progress reports, test results, blockers, reviews | Integrity of coordination and audit evidence |
| Approval records and target fingerprints | Authorisation for commits, merges and deployments |
| Audit log and task event ledger | Repudiation evidence and investigation |
| `BRIDGE_TOKEN_PEPPER`, `BRIDGE_AUDIT_HMAC_KEY`, `BRIDGE_APPROVAL_FINGERPRINT_KEY`, OAuth client secret | Token hashing, audit chain and approval target binding (each key used for one purpose only; see [Key separation and rotation](#key-separation-and-rotation)) |
| Bridge database | All of the above at rest |
| Bridge availability | Agents and humans depend on status, reviews and approvals |

## Roles and principals

Roles are fixed on the `principals` row and are never supplied by the caller. A
credential inherits its role and channel from its principal.

| Role | Principal key | Channel | Surface | How credentialed |
|---|---|---|---|---|
| `m16_agent` | `agent:m16` | `m16` | `/mcp` | Static bearer credential, one for M16 only |
| `m17_agent` | `agent:m17` | `m17` | `/mcp` | Static bearer credential, one for M17 only |
| `coordinator` | one per ChatGPT user delegation | none; read across both | `/mcp` | OAuth 2.1 access token from the bridge authorization server, scope `bridge.status.read` |
| `admin` | `operator:<id>` | none | `/admin/v1` | Operator bearer credential minted only by the local bootstrap CLI (`bridge-admin bootstrap-admin`) on the bridge host |
| `approver` | `operator:<id>` | none | `/admin/v1` | Operator bearer credential minted only by the local bootstrap CLI on the bridge host |

Separation of duties is structural:

- M16 and M17 credentials are always distinct rows bound to different principals.
- The coordinator is a read-only role; no token issued to it can carry a write
  scope.
- An `admin` can create and assign tasks, resolve blockers, record approval
  consumption and manage **agent** credentials. An `admin` cannot decide reviews,
  cannot decide approvals, and cannot mint `admin` or `approver` credentials over
  HTTP.
- An `approver` can decide reviews and approvals and inspect tasks, blockers and
  approvals. Human credentials are never mintable through `/admin/v1`; they require
  local access to the bridge host and database (bootstrap CLI).
- No single human principal can both request and decide an approval. In v1 the
  requester is always an agent principal, so the enforced rule is: the deciding
  principal role is `approver` and the deciding principal id differs from the
  requester's.

## Trust boundaries

```mermaid
flowchart TB
    subgraph untrusted["Untrusted network"]
        AG["Agents M16 / M17"]
        GPT["ChatGPT"]
        HUM["Human operator browser / CLI"]
    end
    subgraph edge["Edge (reverse proxy)"]
        PROXY["TLS termination<br/>body limit, rate limit, no auth logging"]
    end
    subgraph bridge["Bridge trust zone (private)"]
        APP["sentinel-agent-bridge<br/>authN, authZ, domain, audit"]
        HEALTH["/health, /health/ready<br/>internal only"]
    end
    subgraph data["Data zone (private)"]
        DB[("sentinel_bridge database")]
        SEC["DB credentials, token pepper,<br/>audit HMAC key, OAuth client secret"]
    end
    AG -->|"HTTPS, bearer token"| PROXY
    GPT -->|"HTTPS, OAuth bearer"| PROXY
    HUM -->|"HTTPS, operator bearer"| PROXY
    PROXY --> APP
    APP --> DB
    APP --> SEC
    HEALTH --> DB
    SENT["SENTINEL backend, frontend, database"] -.->|"no network, no credentials, no shared data"| bridge
```

Boundaries and controls:

- **Untrusted → edge:** TLS only; request size, connection and rate limits;
  health paths not routed publicly.
- **Edge → bridge:** only `/mcp`, `/oauth/*`, `/.well-known/*` and `/admin/v1`
  are proxied; `/health*` is internal. The proxy forwards `Authorization` but
  never logs headers or bodies and disables caching and buffering for `/mcp`.
- **Bridge → data:** bridge connects with a DML-only role to `sentinel_bridge`;
  migrations use a separate role and are not run by the serving process.
- **Bridge ↮ SENTINEL:** no import, no shared database, no shared JWT or webhook
  secret, no call from the bridge to SENTINEL, and no SENTINEL service reachable
  from the bridge network.

## Authentication

Every request to `/mcp` and `/admin/v1` must carry `Authorization: Bearer <token>`.
There is no anonymous access. Missing, malformed, unknown, expired or revoked
credentials return HTTP `401` with `WWW-Authenticate: Bearer` (for `/mcp`, also
with `resource_metadata` pointing at the protected-resource metadata URL) and a
generic error body that never distinguishes "unknown token" from "expired token".

### Agent credentials (M16, M17)

- Format: `sbr_<key_id>_<secret>`, where `key_id` is a random 12-character
  lowercase alphanumeric identifier (non-secret lookup handle) and `secret` is 32
  random bytes encoded base64url (43 characters), generated with a CSPRNG.
- Storage: only `key_id` and `token_hash = HMAC-SHA-256(BRIDGE_TOKEN_PEPPER, secret)`
  are stored. HMAC comparison is constant time. The plaintext is shown exactly once
  at mint time by the provisioning command and is never retrievable.
- Lookup: find the credential by `key_id`, verify the HMAC hash in constant time,
  check `revoked_at IS NULL`, `expires_at IS NULL OR expires_at > now()`, and that
  the principal is not disabled. Resolve role and channel from the principal row.
- Rotation: `POST /admin/v1/credentials/{id}/rotate` mints a new credential for the
  same principal, sets `replaced_by` on the old row and sets the old row's
  `revoked_at = now + overlap_hours` (`overlap_hours` 0–24, default 4; `0` revokes
  immediately). A credential is treated as revoked when `revoked_at <= now`, so
  the old credential stops working exactly at the end of the overlap window and at
  most two active agent credentials exist per principal during that window. Only
  the newest active credential can be rotated; rotating a superseded credential
  returns `invalid_transition`, and an older superseded credential still in its
  overlap window is revoked immediately when the newest one is rotated.
- Revocation is immediate: `revoked_at` is checked on every request against the
  database (no long-lived auth cache).
- Scope: a credential's role and channel come only from its principal. A credential
  row cannot switch roles.

### Operator credentials (`admin`, `approver`)

- Same token format and hashing as agent credentials, different `credential_type`
  (`admin_bearer`, `approver_bearer`).
- Provisioned only by the local bootstrap CLI (`bridge-admin`) running on the
  bridge host with migrator/owner database access. The CLI prints the token once.
  There is no default account, no default password and no seeded token.
- `/admin/v1` can list, rotate and revoke **agent** credentials. It cannot create,
  rotate or revoke human credentials; that avoids an admin escalating to approver.
- `approver` credentials are intended for humans who review code and approve
  actions; `admin` credentials are for operators who manage tasks and agents.

### Coordinator OAuth 2.1 (ChatGPT)

ChatGPT connectors authenticate to remote MCP servers with OAuth when configured
to do so and send the resulting token as `Authorization: Bearer …`. The bridge is
both the OAuth 2.1 authorization server and the resource server for one
pre-registered client (the ChatGPT connector).

Endpoints (normative details in the [API contract](api-contract.md)):

| Endpoint | Purpose |
|---|---|
| `GET /.well-known/oauth-authorization-server` | Authorization server metadata: issuer, authorization/token/revocation endpoints, PKCE `S256`, supported token endpoint auth methods, scope `bridge.status.read` |
| `GET /.well-known/oauth-protected-resource` | Protected resource metadata for `/mcp`: resource URL, authorization server, required scope |
| `GET /oauth/authorize` | Renders the consent form for the authorization code flow with PKCE S256; requires a registered client and exact redirect URI, and does not accept or validate a pairing code |
| `POST /oauth/authorize` | Consent submission: carries the recorded authorization request plus the single-use pairing code from the local CLI and an explicit approve/deny decision; pairing code validation happens here only |
| `POST /oauth/token` | Authorization code exchange (with PKCE verifier) and refresh token rotation; public client (`none`) or confidential client (`client_secret_basic` / `client_secret_post`) |
| `POST /oauth/revoke` | Revoke an access or refresh token |
| `POST /oauth/register` | Disabled; DCR is not offered by default |

Flow and rules:

- **Pre-registered client only.** Client id, optional secret hash and the exact
  redirect URI allowlist come from configuration. Unregistered `client_id` or a
  redirect URI that is not an exact allowlist match is rejected; wildcards and
  loopback redirects are not accepted.
- **PKCE mandatory.** `code_challenge_method=S256` only; the verifier is checked
  at the token endpoint.
- **Human consent.** The consent submission, `POST /oauth/authorize`, requires a
  pairing code issued by `bridge-admin pair-coordinator`, which requires local
  host/database access and is valid for 10 minutes and single use. The preceding
  `GET /oauth/authorize` only renders the form and never accepts or validates a
  pairing code. The operator sees exactly one scope, `bridge.status.read`, and is
  told the client will see status for M16 and M17. Pairing submissions are rate
  limited per source address and per code (see [Rate limiting and availability](#rate-limiting-and-availability)).
- **Short-lived opaque access tokens.** 256-bit random tokens, stored as
  HMAC-SHA-256 with the pepper, 15-minute lifetime. Each token row records
  `issuer`, `audience`/`resource` (`https://<bridge-host>/mcp`), `scopes`,
  `expires_at` and `revoked_at`. On every `/mcp` request the resource server
  checks: token exists, hash matches in constant time, not expired, not revoked,
  issuer and audience match this bridge, principal is enabled and has role
  `coordinator`, and scope `bridge.status.read` is present. Tokens are opaque, so
  there is no signature to forge; DB lookup provides immediate revocation.
- **Refresh tokens** are opaque, hashed, 30-day lifetime, rotated on every use
  (the previous token is revoked and linked via `replaced_by`). All refresh
  tokens issued from one consent share a `family_id`, and the access tokens
  issued in that family carry the same `family_id`. Refresh is rejected with
  `invalid_grant` if the token is revoked, expired, reused after rotation, or the
  principal or client is disabled. **Reuse revokes the whole family:** presenting
  a refresh token that was already rotated or revoked revokes every refresh token
  and every access token in that `family_id`, including the currently active
  ones, and appends an audit event. The `offline_access` scope is advertised so
  ChatGPT can maintain connectivity; the granted scope set never exceeds
  `bridge.status.read`.
- **Revocation** takes effect on the next request because `/mcp` validates against
  the database every time.

### Failed-authentication handling

- Authentication failures append a security audit event with `request_id`, the
  presented `key_id` when it is syntactically present, route and outcome; the raw
  token is never stored.
- Failed authentication and rate-limit responses are throttled at the proxy per
  source address as well as per credential key, so guessing is impractical.
- In production the bridge refuses to start if `BRIDGE_TOKEN_PEPPER`,
  `BRIDGE_AUDIT_HMAC_KEY`, `BRIDGE_APPROVAL_FINGERPRINT_KEY`,
  `BRIDGE_DATABASE_URL`, `BRIDGE_PUBLIC_BASE_URL` or the OAuth client
  configuration is missing or still a placeholder value; it does not fall back to
  a default secret. The same rule applies to the two keys being equal to each
  other or to the pepper. Startup also fails if a configured previous-key ring is
  not valid JSON, or if the active key version already appears in its ring.

## Authorization

### MCP tool matrix (`/mcp`)

`tools/list` returns only the tools the authenticated role may call, and the same
rule is enforced again inside every tool handler (defence in depth). Calling a
tool not permitted for the principal returns `forbidden`; calling a task outside
the principal's channel returns `task_not_found`, identical to a missing task ID.

| Tool | `m16_agent` | `m17_agent` | `coordinator` | `admin` / `approver` |
|---|---|---|---|---|
| `get_agent_status` | Own agent only | Own agent only | Both agents, or one by filter | Denied: no `/mcp` access (control plane only) |
| `get_next_task` | Allowed (channel `m16`) | Allowed (channel `m17`) | Denied | Denied |
| `submit_progress` | Allowed (own `in_progress` task) | Allowed (own `in_progress` task) | Denied | Denied |
| `submit_test_results` | Allowed (own `in_progress` or `review` task) | Allowed (own `in_progress` or `review` task) | Denied | Denied |
| `request_code_review` | Allowed (own `in_progress` task) | Allowed (own `in_progress` task) | Denied | Denied |
| `report_blocker` | Allowed (own `in_progress` or `review` task) | Allowed (own `in_progress` or `review` task) | Denied | Denied |
| `request_approval` | Allowed (own task, action-type rule) | Allowed (own task, action-type rule) | Denied | Denied |

Unknown tool names return `forbidden` (or JSON-RPC method-not-found for a
non-existent tool at protocol level); no hidden or debug tools are registered.

### Control-plane matrix (`/admin/v1`)

| Endpoint | `admin` | `approver` | Notes |
|---|---|---|---|
| `GET /admin/v1/tasks`, `GET /admin/v1/tasks/{id}` | Yes | Yes | Read-only inspection |
| `POST /admin/v1/tasks` | Yes | No | Creates a `pending` task in a channel |
| `POST /admin/v1/tasks/{id}/assign` | Yes | No | `pending → assigned` or reassignment in the same channel |
| `POST /admin/v1/tasks/{id}/unassign` | Yes | No | `assigned → pending` |
| `GET /admin/v1/reviews` | Yes | Yes | Filter by status, channel, task |
| `POST /admin/v1/reviews/{id}/decision` | No | Yes | `approved` moves the task to `completed`; `changes_requested` returns it to `in_progress` |
| `GET /admin/v1/blockers` | Yes | Yes | Filter by status, channel, task |
| `POST /admin/v1/blockers/{id}/resolve` | Yes | No | Requires a resolution note |
| `GET /admin/v1/approvals` | Yes | Yes | Never exposes secrets; shows target and status |
| `POST /admin/v1/approvals/{id}/decision` | No | Yes | Approve or deny; decider ≠ requester |
| `POST /admin/v1/approvals/{id}/consume` | Yes | Yes | Records outcome against the same target fingerprint; single use |
| `GET /admin/v1/credentials` | Yes | No | Metadata only: `key_id`, principal, type, dates, state; never hashes |
| `POST /admin/v1/credentials` | Yes | No | Creates an **agent** credential; response contains the secret once |
| `POST /admin/v1/credentials/{id}/rotate` | Yes | No | Agent credentials only; bounded overlap |
| `POST /admin/v1/credentials/{id}/revoke` | Yes | No | Agent credentials only |
| `GET /admin/v1/audit` | Yes | Yes | Paginated, read-only |
| `GET /health`, `GET /health/ready` | No auth | No auth | Internal network only; no data beyond status and revision |

Human credentials (including `approver` credentials) are provisioned only by the
local bootstrap CLI, not by any HTTP endpoint. An `admin` credential therefore
cannot be used to grant approval rights.

### Resource-scoping rule

Authorization has two independent layers, both required:

1. **Role check** — the principal's role is permitted to call the tool or
   endpoint (tables above).
2. **Resource check** — every task-scoped query includes
   `channel_key = :caller_channel` for agent principals. The agent identity is
   derived only from the authenticated credential, never from a request field.

For a task ID that exists in another channel, the handler returns the same
`task_not_found` response as for a nonexistent ID, so task IDs cannot be probed
across agents. The repository layer exposes a single
`get_task_for_principal(principal, task_id)` helper; no handler queries tasks by
ID alone.

## Cross-agent isolation

Threat: M16 (or a holder of its credential) submits progress, claims a task,
requests a review or approval, reports a blocker, resolves or modifies M17's work,
or reads M17's status.

Controls:

- Separate credential rows and separate principals for `m16_agent` and
  `m17_agent`; no shared or wildcard channel access.
- Channel is fixed on the principal and on every task; every agent tool derives
  the channel from the credential and ignores any caller-supplied agent or
  channel value in task-scoped tools (the schemas do not contain those fields).
- `get_agent_status` accepts an optional `agent` filter only for the coordinator.
  For an agent principal, a filter naming the other agent is rejected before
  dispatch with HTTP `403` and error code `agent_scope_denied`, and omitting it
  returns only the caller's own agent.
- Cross-channel task access returns `task_not_found` and appends a
  `security.cross_channel_attempt` audit event when the task ID exists in another
  channel.
- `get_next_task` selects only `tasks.channel_key = caller.channel_key` and
  `assigned_agent_key = caller.agent_key` inside the same transaction as the
  status update.
- Progress, test results, blockers, reviews and approvals inherit `channel_key`
  from the task and record the acting agent principal; the audit log records both
  actor and channel.
- The coordinator sees both channels read-only; it cannot mutate, and it cannot
  see credential metadata or audit entries over MCP.
- Database constraints reject a task whose `assigned_agent_key` does not match its
  channel's agent.

Verification (Phase 2+): dedicated tests assert that, for every agent tool, M16's
credential against an M17 task returns `task_not_found` with no state change and
one audit entry; that M16 calling `get_agent_status` for M17 returns
`agent_scope_denied`; that M16 cannot read M17's tasks via any endpoint; and that
coordinator calls to mutating tools return `forbidden`.

## Approval and separation-of-duties controls

| Control | Enforcement |
|---|---|
| Only the owning agent requests an approval | Role + channel check on `request_approval` |
| Action type is explicit and fixed | `action_type` in (`git_commit`, `git_merge`, `deploy`); cannot be changed after creation |
| Target is concrete and validated | Repository `owner/name`, branch names without leading `-` or `..`, commit SHA 7–40 lowercase hex, environment slug; per-action prerequisites in the [architecture](architecture.md#approval-gates) |
| Target cannot be swapped after approval | `target_fingerprint = HMAC-SHA-256(BRIDGE_APPROVAL_FINGERPRINT_KEY, canonical(task_id, action_type, target fields))` recomputed with the key version recorded on the approval (`fingerprint_key_version`) and compared at decision and consumption; mismatch returns `conflict` |
| Approver is human and distinct | `approver` role only; `decided_by` must differ from `requested_by`; DB check constraint and service check |
| Admin cannot approve | Role matrices give `decision` to `approver` only; `/admin/v1` cannot mint approver credentials |
| No auto-approval | New approvals are `pending`; no policy, timeout or retry changes status to `approved` |
| Expiry is enforced | Expired approvals are transitioned to `expired` on access; deciding or consuming an expired approval returns `approval_expired` |
| Single use | Atomic `approved → consumed` transition under row lock; second consumption returns `invalid_transition` |
| Execution is recorded, not performed | Bridge has no git/deploy capability or credentials; consumption stores actor, outcome and evidence reference |
| Merge and deploy prerequisites | `git_merge` requires an `approved` review for the same task, repository and commit; `deploy` also requires an `approved` or `consumed`, unexpired `git_merge` approval for the same task, repository and commit |
| No duplicate open gate | A second request for the same task, action type and target while a `pending` or unexpired `approved` approval exists returns `conflict` |
| Full trail | Request, decision, expiry and consumption each append an audit entry and an approval update timestamp |

Known limitation (accepted in v1): the bridge cannot prove that the human or
process that executed the commit, merge or deploy used the latest approval record.
It provides a recorded, target-bound authorisation that operators and CI must check
out of band. A CI integration that verifies the approval ID is future work.

## Credential, secret and logging hygiene

- **At rest:** tokens are stored only as HMAC-SHA-256 hashes with
  `BRIDGE_TOKEN_PEPPER`; credentials metadata lists expose `key_id`, never the hash
  or secret. Database connections use TLS to the database where the deployment
  supports it and the bridge database role is least privilege.
- **In transit:** TLS 1.2+ from clients to the reverse proxy and from the proxy to
  the bridge on a private network; PostgreSQL TLS or a private network for the DB.
- **In memory:** tokens are held only for the request lifetime; never included in
  logs, traces, metrics labels, audit details or error bodies.
- **Issuance:** the plaintext token appears once in the API response or bootstrap
  CLI output. Operators are instructed not to paste it into task descriptions,
  commits, chat messages or logs. `POST /admin/v1/credentials` responses carry
  `Cache-Control: no-store`.
- **Rotation and revocation:** agent credentials support rotation with bounded
  overlap and immediate revocation over `/admin/v1`. Operator (`admin`,
  `approver`) credentials have no HTTP rotation or revocation: they are revoked on
  the bridge host with `bridge-admin revoke-operator <principal>` and re-issued
  only with `bridge-admin bootstrap-admin` / `bridge-admin bootstrap-approver`.
  OAuth refresh tokens rotate on use, and reuse revokes the whole token family;
  access tokens are 15 minutes; revocation is checked per request.
- **Application logging:** structured logs contain only `request_id`, `principal_id`,
  `principal_role`, `surface`, `tool`/`action`, `task_id`, `outcome`, `status`,
  `error_code`, `duration_ms` and timestamp. Request bodies, tool arguments,
  response bodies, `Authorization`/`Cookie` headers, tokens, pairing codes and the
  database URL are never logged.
- **Redaction filter:** a defence-in-depth filter, modelled on
  `backend/app/core/logging.py`, redacts bearer values, `sbr_…` tokens, JWTs,
  `secret=…`/`token=…` patterns and `otpauth://` URIs from log records before
  emission.
- **Proxy logging:** the reverse proxy must not log `Authorization` headers,
  `/oauth/token` or `/oauth/authorize` query strings, or request bodies. Its access
  log records method, path without query, status, size and proxy request id.
- **Errors:** clients receive code, generic message, safe `details` and
  `request_id`; stack traces, SQL errors, DSNs and token fragments never leave the
  service.
- **Audit details:** stored JSON is bounded and redacted; it never includes raw
  tool arguments, token material or code excerpts. Log excerpts in test results
  are redacted before storage and again before logging.

## Input validation and data integrity

- Every MCP tool and admin request is validated by an explicit strict schema:
  unknown fields are rejected, enums are closed, strings have maximum lengths,
  arrays have maximum item counts, integers have range bounds, and identifiers
  use allowlist regular expressions (`repository`, `branch`, `commit_sha`,
  `environment`, `idempotency_key`).
- JSON bodies are capped at 32 KiB of tool arguments in the app and 64 KiB at the
  proxy; JSON nesting depth is capped at 8; content types other than JSON are
  rejected.
- All SQL uses parameterised queries through SQLAlchemy; no string-built SQL.
- Stored free text (task titles, descriptions, progress summaries, blocker
  details, review notes) is untrusted data. The bridge never evaluates it,
  renders it as HTML/Markdown, fetches URLs from it, or acts on instructions in
  it. MCP responses return it as JSON strings only, with no embedded tool
  directives. The bridge cannot control how ChatGPT interprets agent-submitted
  text; operators should treat progress and blocker text as data and the
  `coordinator` role has no write tools, which bounds the impact of prompt
  injection to misleading status text that is visible to the human control plane.
- Test results are recorded as reported. Validation rejects internally
  inconsistent counts (`total != passed + failed + skipped + errors`,
  `result = passed` with failures or errors, `result = failed` without a failure,
  `result = error` without an error) so accidental or careless claims are flagged
  while honest failures are stored and never hidden.
- Timestamps are server-generated UTC; client-supplied timestamps are rejected.
- Lifecycle transitions are validated in the transaction against the locked task
  row; idempotency keys prevent duplicate effects on retries.

## Rate limiting and availability

| Layer | Limit |
|---|---|
| Reverse proxy | Per-IP connection and request limits; body ≤ 64 KiB; header size limit; timeouts; no HTTP/1.0 or malformed requests |
| Application | Per-credential sliding window, default 120 requests/minute (`BRIDGE_RATE_LIMIT_PER_MINUTE`), returns `429 rate_limited` with `Retry-After` |
| Authentication failures | Additional per-IP throttle at the proxy and per-`key_id` backoff in the app; never reveals whether a key id exists |
| Database | Statement timeout 5 s; per-request transaction timeout; connection pool capped |
| Result sizes | `get_agent_status` lists capped at 20 items per list; admin lists paginated (`limit` 1–100, default 50) |
| OAuth | Authorization codes single use and 5-minute lifetime; token endpoint rate limited per client and IP |
| OAuth pairing submissions (`POST /oauth/authorize`) | Per pairing code: 5 failed submissions invalidate the code (`BRIDGE_OAUTH_PAIRING_MAX_ATTEMPTS`); per source address: 10 submissions per 15 minutes (`BRIDGE_OAUTH_PAIRING_RATE_LIMIT_PER_15_MIN`), enforced at the proxy, returning `429` with `Retry-After` |
| OAuth authorization page (`GET` and `POST /oauth/authorize`) | Per source address: 60 requests per minute (`BRIDGE_OAUTH_AUTHORIZE_RATE_LIMIT_PER_MINUTE`), enforced at the proxy, returning `429` with `Retry-After` |

The source address for the OAuth limits is the client address observed by the
reverse proxy. The proxy strips client-supplied forwarding headers and passes the
observed address in one trusted header; the bridge never trusts `X-Forwarded-For`
from the client. The proxy enforces these limits for every instance, including
the unauthenticated `/oauth/authorize` routes that the per-credential application
limiter does not cover.

The application limiter is in memory and per instance. With one bridge instance
that matches the SENTINEL pattern; when scaled out, the proxy (or a shared store
added in a later phase) owns the global limit.

## Key separation and rotation

`BRIDGE_TOKEN_PEPPER`, `BRIDGE_AUDIT_HMAC_KEY` and
`BRIDGE_APPROVAL_FINGERPRINT_KEY` are three independent secrets with separate
purposes and rotation schedules. No key is reused for another purpose, and a
missing key fails startup.

| Key | Used for | Never used for |
|---|---|---|
| `BRIDGE_TOKEN_PEPPER` | HMAC-SHA-256 hashing of bearer tokens, OAuth authorization codes and refresh tokens at rest | Audit chain, approval fingerprints |
| `BRIDGE_AUDIT_HMAC_KEY` | Audit `entry_hash` chain | Approval fingerprints, token hashing |
| `BRIDGE_APPROVAL_FINGERPRINT_KEY` | Approval `target_fingerprint` | Audit chain, token hashing |

The audit and fingerprint keys are versioned. Each new row records the active
version (`audit_log.key_version`, `approvals.fingerprint_key_version`), and
verification selects the key by the version recorded on the row, not by the
current active version. Retired keys stay in
`BRIDGE_AUDIT_HMAC_PREVIOUS_KEYS` / `BRIDGE_APPROVAL_FINGERPRINT_PREVIOUS_KEYS`
as a JSON object `{version: key}`. `BRIDGE_TOKEN_PEPPER` is not versioned in v1;
its rotation is open decision 4 below.

**Rotating `BRIDGE_AUDIT_HMAC_KEY`** (independent of the fingerprint key):

1. Generate a new key and a new version label (for example `2027-06`).
2. Add the current key to `BRIDGE_AUDIT_HMAC_PREVIOUS_KEYS` under its current
   version, set the new key as `BRIDGE_AUDIT_HMAC_KEY` with the new
   `BRIDGE_AUDIT_HMAC_KEY_VERSION`, and restart the bridge.
3. New audit rows are signed with the new key and record the new version. The
   existing chain is not re-hashed: `prev_hash` still points to the previous
   row's `entry_hash`, and `bridge-admin audit verify` verifies each row with the
   key version that row records.
4. Keep every previous key for as long as any audit row signed with it is
   retained (`BRIDGE_AUDIT_RETENTION_DAYS`, 365 days by default). Removing a
   previous key early makes its retained rows unverifiable; verification fails
   closed and names the missing version.

**Rotating `BRIDGE_APPROVAL_FINGERPRINT_KEY`** (independent of the audit key):

1. Generate a new key and version label.
2. Add the current key to `BRIDGE_APPROVAL_FINGERPRINT_PREVIOUS_KEYS`, set the
   new key and `BRIDGE_APPROVAL_FINGERPRINT_KEY_VERSION`, and restart the bridge.
3. New approval requests compute the fingerprint with the new key and record its
   version. Existing `pending` and `approved` approvals still verify with the
   version recorded on their row, so rotating the key does not invalidate them.
4. Remove a previous key once no approval row references its version and the
   approval and audit retention periods for those rows have passed. Pending
   approvals are still denied or expired through the normal workflow.

Both rotations are configuration changes plus a restart, not HTTP operations. No
key is readable or rotatable through `/admin/v1`, `/mcp` or the CLI, and no key
appears in logs, audit details or errors. A contract test asserts that the audit
chain changes when the audit key is tampered with and remains intact across an
approval-key rotation, and vice versa.

## Audit

- **What is recorded:** credential creation, rotation and revocation; bootstrap
  provisioning; authentication success (sampled per principal per minute) and
  every authentication failure; every tool call with outcome (allowed, denied,
  validation error, conflict); every admin mutation; task create/assign/unassign;
  review request/decision; blocker create/resolve; approval request/decision/
  expiry/consumption; OAuth authorize, code issue, token issue, refresh, revoke,
  and consent pairing; cross-channel attempts; readiness failures.
- **Where:** append-only `audit_log` table with `prev_hash` and
  `entry_hash = HMAC-SHA-256(BRIDGE_AUDIT_HMAC_KEY, prev_hash || canonical fields)`.
  The app database role has `INSERT` and `SELECT` only on `audit_log` and
  `task_events`; `UPDATE` and `DELETE` are not granted. Fields include
  `request_id`, principal id and role, surface, action, channel, task id, resource
  id, outcome and bounded redacted details.
- **Verification:** `bridge-admin audit verify` recomputes the chain and reports
  the first broken entry. Retention purge and archival run as an explicit admin
  command, never silently.
- **Access:** `GET /admin/v1/audit` is readable by `admin` and `approver` only,
  paginated, and returns no secret material. Over MCP, no role can read the audit
  log.
- **Correlation:** `request_id` is generated at the proxy or app (validated
  pattern `[A-Za-z0-9._-]{1,64}`), returned in errors, and recorded in logs and
  audit rows.

## Threat model

| Threat | Example | Controls | Residual risk |
|---|---|---|---|
| Spoofing — agent credential theft | Stolen M16 token used by another party | TLS, hashed at rest, one credential per agent, rate limits, audit by `key_id`, rotation/revocation, optional IP allowlist at proxy | Until revoked, token works from anywhere; limit exposure and rotate |
| Spoofing — coordinator token theft | Stolen ChatGPT OAuth token | 15-minute access token, PKCE, exact redirect allowlist, hashed tokens, immediate revocation, read-only scope, audit by principal | Read-only status disclosure until revoked |
| Spoofing — fake OAuth client | Unregistered client or redirect URI tries to obtain a token | Pre-registered client id, exact redirect URI allowlist, PKCE S256, human pairing consent, no DCR | Redirect URI configuration errors must be reviewed |
| Tampering — database or history edits | Operator edits task status or deletes events | DML-only app role, append-only grants on ledgers, hash-chained audit, HMAC key separate from DB credentials, optimistic locking, transition tests | A host compromise holding the HMAC key could reforge the chain; out-of-band log shipping is future work |
| Tampering — approval target swap | Approve a merge for commit A, use it for commit B | Target fingerprint recomputed at decision and consumption, single use, binding to task/repository/branch/environment/commit | Execution system must actually check the approval out of band |
| Repudiation | Agent or human denies an action | Authenticated principals, append-only `task_events` and `audit_log`, request ids, timestamps | Shared operator credentials defeat individual attribution; one credential per human |
| Information disclosure — cross-agent | M16 reads or submits to M17's task | Role matrix, channel predicate in every query, uniform `task_not_found`, audit of attempts, no agent/channel fields in task-scoped tools | Task IDs are random UUIDs; no enumeration |
| Information disclosure — logs/errors | Token or DSN in logs or error body | Logging allowlist, redaction filter, generic errors, no proxy auth logging, no-store on issuance | Misconfigured proxy could log headers; proxy config review is a deployment gate |
| Information disclosure — coordinator | ChatGPT sees more than status | Single read-only scope, `tools/list` filtering, handler role check, no credential/audit access | Status text from agents may contain sensitive repo detail; agents must not paste secrets |
| Denial of service | Flood of tool calls or huge payloads | Proxy limits, app per-credential limiter, 32 KiB tool args, list caps, statement timeouts | Single-instance saturation without proxy limits |
| Elevation of privilege | Admin mints approver token; agent approves its own work; coordinator writes | Approver tokens only via local bootstrap CLI; decision endpoints approver-only; requester ≠ decider; role fixed on principal; no write tools for coordinator | Compromise of the bridge host and DB owner role is game over; host hardening required |
| Prompt injection via agent text | Progress text tells ChatGPT to approve/merge | Coordinator has no write tools; approvals require human approver on a separate surface; bridge treats text as data, never instructions | Human approver may be socially engineered; review evidence before deciding |
| Supply chain | Compromised MCP SDK or dependency | Pin exact versions and lockfile, minimal dependency set, review updates, no post-install scripts from untrusted packages, vulnerability scan in CI | Standard dependency risk |
| Misconfiguration | Missing secret, open health endpoint, public DB | Fail-closed startup checks, production refuses placeholders, health internal only, separate compose network, deployment checklist | Depends on deployment review |
| Unauthorised action by bridge | Bridge commits or deploys | No git/deploy code, credentials or network path; approval flow records only; read-only root filesystem | None by design; regression tests assert absence of exec/git calls |

## Residual risks and assumptions

- The bridge trusts the host, database and reverse proxy operator. A compromised
  host can read application secrets and act as the bridge.
- Agent hosts must protect their bearer tokens. The roadmap asks whether short-lived
  per-run agent tokens are needed; they are not in v1.
- ChatGPT's interpretation of agent-provided text is outside the bridge's control;
  read-only coordinator tools and human approvals bound the impact.
- The v1 model has no second approver. Production deployments may require a
  two-person rule; that is an open decision in the roadmap.
- The bridge does not verify that code review inspected the actual commit; the
  approver does that out of band and records the decision.
- Availability depends on a single bridge instance and its database; there is no
  HA design in v1.

## External deployment security requirements

These are mandatory before the MCP endpoint is exposed to ChatGPT:

1. **Public endpoint:** a stable HTTPS URL ending in `/mcp`, TLS 1.2+ with modern
   ciphers, HSTS at the proxy, valid certificate; or OpenAI Secure MCP Tunnel if
   the service must stay private (the tunnel becomes the trust edge and must be
   configured with its own credentials and access controls).
2. **Proxy hardening:** expose only `/mcp`, `/oauth/*`, `/.well-known/*` and
   `/admin/v1`; keep `/health*` internal; disable caching and response buffering
   for `/mcp`; strip hop-by-hop and client-supplied forwarded headers and pass the
   observed client address in one trusted header; enforce body, header, connection
   and rate limits, including the per-source-address OAuth limits; never log
   `Authorization` or bodies. CORS: by default the bridge emits no
   `Access-Control-Allow-Origin` header and rejects cross-origin preflight
   requests; the recommended policy is same-origin only with no wildcard origins
   (open security decision 9).
3. **Network placement:** bridge and database on a private network; database not
   reachable from the internet; no route from the bridge network to SENTINEL
   production services, git hosts or deploy targets.
4. **OAuth configuration:** `BRIDGE_PUBLIC_BASE_URL` is the public HTTPS origin;
   the registered redirect URI is an exact match for the ChatGPT connector's
   callback; client secret (if confidential) is stored in a secret store; PKCE is
   enforced; DCR is disabled.
5. **Operator access:** `/admin/v1` is reachable only from an operator network or
   VPN and further protected by the proxy; operator tokens are issued through the
   local bootstrap CLI and stored in a password manager or secret store.
6. **Secrets:** `BRIDGE_DATABASE_URL`, `BRIDGE_TOKEN_PEPPER`, `BRIDGE_AUDIT_HMAC_KEY`,
   `BRIDGE_APPROVAL_FINGERPRINT_KEY`, their previous-key rings and the OAuth
   client secret live in the deployment secret store, are unique to the bridge,
   are never committed, are kept distinct from one another, are rotated on a
   schedule by the procedure in
   [Key separation and rotation](#key-separation-and-rotation) and after any
   suspected exposure, and are absent from logs, images and CI output.
7. **Time and backups:** NTP-synchronised UTC clocks on proxy, bridge and database;
   daily encrypted backups of `sentinel_bridge` with tested restore.
8. **Monitoring:** alert on authentication failure spikes, rate-limit events,
   cross-channel attempts, readiness failures, unexpected 5xx responses and audit
   chain verification failure. Logs ship to a store the bridge operator cannot
   silently edit, when available.
9. **Optional IP allowlist:** if the proxy restricts ingress, use OpenAI's
   published connector IP ranges (retrieved from their documentation at deployment
   time and kept updated) in addition to, never instead of, authentication.

## Security verification checklist (Phase 1+ exit gates)

| Check | Test approach |
|---|---|
| Missing, malformed, expired, revoked and cross-role tokens are rejected with 401/403 and no resource change | Integration tests over the real HTTP/MCP transport |
| M16 cannot access, mutate or infer M17 tasks or status; M17 likewise | Table-driven tests over all seven tools + audit assertions |
| `tools/list` is filtered by role; denied calls are enforced again in handlers | Contract tests with each role credential |
| Coordinator can call only `get_agent_status` and only with read scope | Role tests + OAuth token scope tests |
| Admin cannot decide reviews/approvals and cannot mint approver credentials | Role and endpoint tests |
| Approval requires approver role, distinct decider, valid target fingerprint, unexpired status and single consumption | State-machine and concurrency tests |
| Replaying an idempotency key returns the same response; different payload returns `idempotency_conflict` | Replay tests for all six mutating tools |
| Submitted secrets/tokens never appear in logs, audit details or error responses | Redaction tests with canary tokens |
| Audit chain detects any modified or removed row | Tamper test on a test database |
| Bridge has no SENTINEL imports, no SENTINEL env reads and no outbound HTTP | Static import/route test and dependency test |
| Fail-closed startup with missing or placeholder secrets | Config tests |
| Health endpoints leak no connection string or error detail | Response-schema tests |
| The audit key and approval fingerprint key are distinct; startup rejects equal or missing keys | Config tests: audit key equals fingerprint key, equals pepper, missing, placeholder |
| Rotating the audit key keeps every existing audit row verifiable and new rows signed with the new `key_version` | Rotation test: verify across a key-version boundary; old rows fail if the previous key is removed |
| Rotating the approval fingerprint key keeps `pending` and `approved` approvals verifiable; new approvals record the new version | Rotation test: approve before rotation, consume after; tamper with one key and assert the other's rows are unaffected |
| A reused refresh token revokes its whole family (all refresh and access tokens in the `family_id`) | Integration test: rotate, replay the old token, then use the newest refresh token and an access token — both rejected |
| Pairing-code brute force is bounded per code and per source address | Integration test: five wrong submissions invalidate the code; a sixth code from one address hits `429` with `Retry-After`; spoofed `X-Forwarded-For` does not reset the limit |
| No wildcard CORS: `/mcp`, `/admin/v1` and `/oauth/*` return no `Access-Control-Allow-Origin` and cross-origin preflight is rejected | HTTP response-header tests, once the CORS decision is applied |

## Open security decisions for Phase 1

None of the items below is implemented by the Phase 0 design. Where a
recommendation is given, it is the default to adopt unless the project owner
decides otherwise; it is not current behaviour.

1. Agent credential lifetime: long-lived rotating bearer token versus short-lived
   per-run tokens issued out of band. **Also decide rotation cadence, expiry and
   revocation drill** (recommended: rotate every 90 days with a 4-hour overlap,
   revoke immediately on suspicion, rehearse revocation before external
   exposure). Today the design only says static agent credentials are rotatable
   over `/admin/v1`; no schedule or expiry is set.
2. Production deploys: one approver or two distinct approvers (four-eyes).
3. Public HTTPS endpoint versus OpenAI Secure MCP Tunnel for the ChatGPT
   connection, and whether an IP allowlist is practical.
4. `BRIDGE_TOKEN_PEPPER` rotation procedure (a `previous pepper` verification
   window versus full agent credential re-issuance). The audit and approval
   fingerprint keys have rotation procedures in
   [Key separation and rotation](#key-separation-and-rotation); the pepper does
   not yet.
5. Whether a later phase adds an out-of-band CI check that verifies approval IDs
   before allowing merge or deploy automation. **Open; not enforced in v1.** The
   bridge only records approvals; a human with merge or deploy rights can act
   without one. Recommendation: a CI check that queries `/admin/v1` for an
   `approved` or `consumed` approval matching the task, repository and commit
   SHA, and fails closed when the bridge is unreachable, running before every
   production deploy (roadmap Q8).
6. Whether audit rows should also be shipped to append-only external storage for
   stronger tamper evidence.
7. **Content binding of `git_commit` approvals.** For `git_commit` no commit SHA
   exists when approval is requested, so the target fingerprint covers only
   `task_id`, action type, repository and branch; an approval valid for up to
   `BRIDGE_APPROVAL_MAX_TTL_HOURS` (168 h) therefore covers whatever is committed
   to that branch in that window. **Not bound to commit content in v1.**
   Recommendation: a shorter TTL for `git_commit` (1 h) and/or binding the
   fingerprint to a staged diff hash or proposed patch digest, decided before
   Phase 5 (roadmap Q9).
8. **MFA for operator and approver credentials.** `admin` and `approver` bearer
   tokens are single factor; the design has no MFA. Recommendation: require MFA
   at the SSO/VPN edge in front of `/admin/v1` (and record the authenticated
   human in the proxy access log), decided before external exposure (roadmap
   Q11).
9. **CORS policy.** No CORS policy is enforced beyond the proxy default, and no
   browser-based operator console is in scope. Recommendation: same-origin only —
   the bridge emits no `Access-Control-Allow-Origin` header for `/mcp`,
   `/admin/v1` or `/oauth/*`, rejects cross-origin preflight requests, sets no
   cross-origin cookies, and serves any future operator UI from the same origin.
   Never configure wildcard origins (`*`) or reflect the `Origin` header.
10. **Refresh-token family revocation** on reuse and **per-source-address OAuth
    limits** are specified in this revision but are not yet implemented; they
    are exit gates for Phase 3.
