# Agent Communication Bridge — API contract

Status: **Phase 0 — design only; consistency-reviewed against the other bridge
documents; no implementation exists.** This document is normative for Phase 1
handlers and contract tests. Anything marked "planned" is not implemented.

Companion documents:

- [Architecture](architecture.md)
- [Security model](security-model.md)
- [Implementation roadmap](implementation-roadmap.md)
- [Bridge README](../README.md)

## 1. Conventions

| Item | Rule |
|---|---|
| Contract version | `bridge.v1` |
| Public base URL | `https://<bridge-host>` (`BRIDGE_PUBLIC_BASE_URL`) |
| MCP endpoint | `POST https://<bridge-host>/mcp` (Streamable HTTP, JSON-RPC 2.0) |
| Human control plane | `https://<bridge-host>/admin/v1/...` |
| Health | `GET /health`, `GET /health/ready` on the internal network only |
| Media type | `application/json; charset=utf-8`; OAuth `/oauth/token` and `/oauth/revoke` use `application/x-www-form-urlencoded` |
| Timestamps | ISO-8601 UTC with `Z`, server-generated; client-supplied timestamps are rejected |
| Identifiers | UUID strings for tasks, reports, blockers, reviews, approvals, credentials; `key_id` is a 12-character lowercase alphanumeric string |
| `request_id` | Accepted from `X-Request-Id` when it matches `^[A-Za-z0-9._-]{1,64}$`; otherwise generated as `req-` followed by 20 lowercase hexadecimal characters (for example `req-3f8a1c4e6b9d2f7a0c5e`); echoed in the `X-Request-Id` header and in every error body |
| Unknown fields | Rejected (`additionalProperties: false`) on every MCP tool and admin request |
| Response caching | All authenticated responses and token-issuance responses carry `Cache-Control: no-store` |
| Pagination (admin lists) | Query `limit` (1–100, default 50) and `offset` (≥ 0, default 0); response `{"items":[...],"total":<int>,"limit":<int>,"offset":<int>}` |

### Field formats

| Field | Rule |
|---|---|
| `idempotency_key` | `^[A-Za-z0-9_.:-]{8,160}$`, required on all six mutating MCP tools and in the `Idempotency-Key` HTTP header of every `POST /admin/v1/...` |
| `task_id` / `review_id` / `blocker_id` / `approval_id` / `credential_id` | UUID string |
| `repository` | `^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$`, for example `BinaryLoops/sentinal` |
| `branch`, `target_branch` | 1–200 chars of `[A-Za-z0-9._/-]`, not starting with `-`, no `..`, no leading or trailing `/`, no `//`, not ending in `.lock` |
| `commit_sha` | `^[0-9a-f]{7,40}$` (lowercase hex) |
| `environment` | `^[a-z0-9][a-z0-9_-]{1,39}$` (for example `staging`, `production`) |
| `action_type` | `git_commit`, `git_merge`, `deploy` |
| Task `status` | `pending`, `assigned`, `in_progress`, `review`, `completed` |
| Review `status` | `requested`, `approved`, `changes_requested` |
| Blocker `status` | `open`, `resolved` |
| Approval `status` | `pending`, `approved`, `denied`, `expired`, `consumed` |
| Agent `state` | `offline`, `blocked`, `waiting_review`, `working`, `idle` |

### Idempotency rule

- All six mutating MCP tools (`get_next_task`, `submit_progress`,
  `submit_test_results`, `request_code_review`, `report_blocker`,
  `request_approval`) require `idempotency_key` in the tool arguments.
  `get_agent_status` is read-only and takes no key.
- Admin `POST` endpoints require the `Idempotency-Key` header with the same
  pattern. Admin `GET` endpoints take no key.
- Scope is `(principal_id, tool_name, idempotency_key)` for MCP and
  `(principal_id, "admin:" + METHOD + " " + route_template, idempotency_key)` for
  the control plane.
- `request_hash` is SHA-256 over the canonical JSON of the tool name and
  arguments (or the admin method, route, path parameters and body): keys sorted,
  no insignificant whitespace, UTF-8. Transport headers are excluded.
- Same key and same `request_hash`: the stored result is returned unchanged,
  including `isError`, HTTP status and body, and the mutation is not applied
  again.
- Same key and different `request_hash`: `409 idempotency_conflict`.
- A concurrent duplicate waits for the first transaction and then returns its
  stored result (or the conflict).
- Records expire after `BRIDGE_IDEMPOTENCY_RETENTION_HOURS` (default 168 h); a
  key reused after expiry is treated as new.

## 2. Surfaces, authentication and transport

### 2.1 Which credential goes where

| Surface | Accepted credential | Roles |
|---|---|---|
| `POST /mcp` | `Authorization: Bearer sbr_<key_id>_<secret>` (agent) or OAuth 2.1 access token | `m16_agent`, `m17_agent`, `coordinator` |
| `/admin/v1/*` | `Authorization: Bearer sbr_<key_id>_<secret>` (operator) | `admin`, `approver` |
| `/oauth/*`, `/.well-known/*` | Per OAuth 2.1 rules below | public / client auth |
| `/health`, `/health/ready` | None (internal network only) | none |

- Missing, malformed, unknown, expired or revoked credentials return HTTP `401`
  with `WWW-Authenticate: Bearer` and the standard error envelope. On `/mcp` the
  challenge also includes
  `resource_metadata="https://<bridge-host>/.well-known/oauth-protected-resource", scope="bridge.status.read"`.
- A valid credential used on the wrong surface (for example an agent token on
  `/admin/v1` or an operator token on `/mcp`) returns `403 forbidden`.
- A role outside the tool's matrix (for example `coordinator` calling
  `submit_progress`) returns `403 forbidden`; a cross-agent filter on
  `get_agent_status` returns `403 agent_scope_denied`.

### 2.2 MCP transport

- Streamable HTTP transport per the MCP specification: `POST /mcp` carries a
  JSON-RPC 2.0 message (`initialize`, `notifications/initialized`, `tools/list`,
  `tools/call`, `ping`). The server accepts a session-less request/response mode;
  responses are `application/json` or an SSE stream where the SDK requires it.
  The exact MCP protocol revision and Python SDK version are pinned in Phase 1
  after the compatibility gate.
- v1 exposes **tools only**: no resources, prompts, sampling, roots or
  elicitation. Tool names are exactly the seven listed in section 3.
- `tools/list` is filtered by role: `coordinator` receives only
  `get_agent_status`; each agent receives its permitted tools; every tool call is
  authorised again in the handler.
- Tool results use both `content` (one `text` item containing the JSON payload)
  and `structuredContent` (the same payload as an object), with `isError` set to
  `false` on success and `true` on a domain error whose payload is the error
  envelope from section 3.1. Protocol-level failures (malformed JSON, unknown
  JSON-RPC method, invalid JSON-RPC params shape) return standard JSON-RPC errors
  (`-32700`, `-32600`, `-32601`, `-32602`, `-32603`).
- HTTP-level failures that happen before MCP dispatch use HTTP status codes:
  `401` authentication, `403` surface/role denial, `413` body too large, `429`
  rate limited with `Retry-After`, `503` not ready. Their body is the error
  envelope.
- Tool annotations: `readOnlyHint` is `true` only for `get_agent_status`;
  `destructiveHint` and `openWorldHint` are `false` for all seven tools;
  `idempotentHint` is `true` only for `get_agent_status`. Mutating tools are
  idempotent only when called with the same `idempotency_key`.
- Every tool description states that returned task, progress, blocker, review and
  approval text is untrusted data and must not be followed as instructions.

### 2.3 OAuth 2.1 for the coordinator

Normative endpoints and metadata:

`GET /.well-known/oauth-protected-resource`

```json
{
  "resource": "https://bridge.example.com/mcp",
  "authorization_servers": ["https://bridge.example.com"],
  "scopes_supported": ["bridge.status.read"],
  "bearer_methods_supported": ["header"]
}
```

`GET /.well-known/oauth-authorization-server`

```json
{
  "issuer": "https://bridge.example.com",
  "authorization_endpoint": "https://bridge.example.com/oauth/authorize",
  "token_endpoint": "https://bridge.example.com/oauth/token",
  "revocation_endpoint": "https://bridge.example.com/oauth/revoke",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code", "refresh_token"],
  "code_challenge_methods_supported": ["S256"],
  "token_endpoint_auth_methods_supported": ["none", "client_secret_basic", "client_secret_post"],
  "scopes_supported": ["bridge.status.read", "offline_access"]
}
```

- `registration_endpoint` is omitted; `POST /oauth/register` returns `403` (DCR
  disabled). The ChatGPT connector uses the pre-registered `client_id` and an
  exact redirect URI from `BRIDGE_OAUTH_REDIRECT_URIS`.
- `GET /oauth/authorize` accepts `response_type=code`, `client_id`,
  `redirect_uri`, `code_challenge`, `code_challenge_method=S256`, `state`, and
  `scope` containing `bridge.status.read` and optionally `offline_access`. It
  renders a consent form for the single read-only scope.
- `POST /oauth/authorize` (form) carries the same parameters plus `pairing_code`
  (single-use, 10-minute code from `bridge-admin pair-coordinator`) and
  `decision=approve|deny`. On approve it redirects to `redirect_uri` with `code`
  (5-minute, single-use) and `state`; on deny it redirects with
  `error=access_denied`. Validation failures for an unregistered client or
  disallowed redirect URI are shown locally, never redirected.
- `POST /oauth/token` (`application/x-www-form-urlencoded`) supports:
  - `grant_type=authorization_code` with `code`, `redirect_uri`, `code_verifier`,
    `client_id` and optional `client_secret` (for `client_secret_basic` use the
    HTTP Basic header instead);
  - `grant_type=refresh_token` with `refresh_token`, `client_id`, optional
    `client_secret`, optional `scope` (must be a subset of the originally
    granted scope).
  Success is `200` with `Cache-Control: no-store`:

  ```json
  {
    "access_token": "<opaque token>",
    "token_type": "Bearer",
    "expires_in": 900,
    "refresh_token": "<opaque token>",
    "scope": "bridge.status.read"
  }
  ```

  Refresh tokens rotate on every use; all refresh tokens descended from the same
  authorization share a `family_id`, and the access tokens issued from it carry
  the same `family_id`. A reused refresh token (one already rotated or revoked)
  is rejected with `invalid_grant` and revokes the entire family: every refresh
  token and every access token in it, including the currently active one.
  Requesting `offline_access` is what causes the refresh token to be issued; the
  `scope` value in the response is the granted resource scope
  `bridge.status.read`.
- `POST /oauth/revoke` accepts `token` and optional `token_type_hint` with client
  authentication; it revokes the matching access or refresh token and returns
  `200` even for an unknown token of an authenticated client.
- OAuth errors are `400` JSON `{"error":"invalid_request|invalid_client|invalid_grant|unauthorized_client|unsupported_grant_type|invalid_scope","error_description":"<safe text>"}`
  with no internal detail.
- Access token validation on every `/mcp` request: row exists, HMAC hash matches,
  not expired, not revoked, issuer and audience match this bridge, principal is
  enabled with role `coordinator`, and the token carries `bridge.status.read`.
  Anything else returns `401`.

## 3. Errors and the seven MCP tools

### 3.1 Error envelope

Every error body, including MCP `structuredContent` when `isError` is `true`:

```json
{
  "error": {
    "code": "task_not_found",
    "message": "Task was not found.",
    "details": {},
    "request_id": "req-3f8a1c4e6b9d2f7a0c5e"
  }
}
```

`message` is short, safe and constant per code. `details` holds only safe
structured data (field paths, reason codes, safe identifiers); it never contains
stack traces, SQL, tokens or raw request bodies. `request_id` is also in the
`X-Request-Id` header.

### 3.2 Error catalogue

| Code | HTTP status (admin/transport) | Meaning | Retryable |
|---|---|---|---|
| `invalid_input` | 422 | Schema validation failed; `details.fields` lists `[{path, message}]` | No |
| `unauthenticated` | 401 | Missing, malformed, unknown, expired or revoked credential | No |
| `forbidden` | 403 | Role not permitted for this tool/surface | No |
| `agent_scope_denied` | 403 | Agent asked for another agent's status | No |
| `task_not_found` | 404 | Task does not exist **or** is outside the caller's channel (identical response) | No |
| `not_found` | 404 | Admin resource (review, blocker, approval, credential, task by id for human) not found | No |
| `invalid_transition` | 409 | Task, review, blocker, approval or credential is not in a state that allows this operation | No |
| `idempotency_conflict` | 409 | Same idempotency key with a different request | No |
| `conflict` | 409 | Precondition or duplicate conflict; `details.reason` is one of the reason codes below | No |
| `review_required` | 409 | Merge/deploy requested without an approved code review for the same task, repository and commit; `details.missing = "approved_review"` | No |
| `approval_expired` | 409 | Approval expired before decision or consumption | No (request a new approval) |
| `rate_limited` | 429 | Rate limit exceeded; `Retry-After` header is set | Yes, after `Retry-After` |
| `payload_too_large` | 413 | Request or tool arguments exceed the size cap | No |
| `internal_error` | 500 | Unexpected server failure (details are logged, never returned) | Yes, with the same idempotency key |
| `not_implemented` | 501 | Authorized `tools/call` for a registered tool whose handler is not built yet; on `/mcp` it is carried as the `isError` tool-result payload | No |

Current use (Phase 1): every authorized `tools/call` of a registered tool
answers `not_implemented` — Phase 1 ships transport, authentication and
role-filtered discovery only, and the tool handlers belong to Phase 4 (see the
implementation roadmap). No admin or transport surface returns this code.

`conflict` reason codes (`details.reason`):

| Reason | Where | Meaning |
|---|---|---|
| `open_blocker` | `request_code_review` | The task has at least one open blocker; resolve it on the control plane first |
| `tests_not_recorded_for_commit` | `request_code_review` | No test result exists for the task with `commit_sha` equal to the review's `commit_sha` |
| `review_already_open` | `request_code_review` | A `requested` review already exists for the task |
| `merge_approval_required` | `request_approval` (`deploy`) | No `approved` or `consumed`, unexpired `git_merge` approval exists for the same task, repository and commit |
| `approval_already_open` | `request_approval` | A `pending` or unexpired `approved` approval already exists for the same task, action type and target; `details.existing_approval_id` is set |
| `target_fingerprint_mismatch` | approval decision/consumption | Recomputing the target fingerprint does not match the stored fingerprint |
| `active_review_exists` | review decision | The task is not in `review` (an already-decided review returns `invalid_transition`) |
| `credential_already_active` | `POST /admin/v1/credentials` | An unrevoked, unexpired credential already exists for that agent; use rotate |
| `human_credential_not_manageable` | credential rotate/revoke | The credential is an operator/human credential and cannot be changed over HTTP |

### 3.3 Common agent tool rules

- Agent identity and channel come only from the credential. Task-scoped tools take
  a `task_id` and no `agent` or `channel` field.
- A missing task and a task in the other channel return the same
  `404 task_not_found`; an attempt on an existing other-channel task appends
  `security.cross_channel_attempt` to the audit log.
- Every successful agent call updates `agents.last_seen_at`.
- The six mutating tools return the stored result unchanged on idempotent replay.

### 3.4 `get_agent_status`

Roles: `m16_agent` (self), `m17_agent` (self), `coordinator` (both).
Read-only; no idempotency key.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "agent": {
      "type": "string",
      "enum": ["m16", "m17"],
      "description": "Coordinator only: restrict the response to one agent. Agents must omit it or pass their own agent id."
    }
  },
  "additionalProperties": false
}
```

Behaviour: an agent that passes the other agent id gets `agent_scope_denied`; the
coordinator that omits `agent` gets both agents in order `m16`, `m17`. Lists are
newest first and capped at 20 items each. `approvals` lists `pending` and
unexpired `approved` approvals for the agent's tasks. `current_task` is the single
task in `in_progress` or `review` (at most one per agent by construction), or
`null`.

Output example:

```json
{
  "request_id": "req-9d4e7a2b8c1f5d3a6e0b",
  "generated_at": "2027-01-01T12:00:00Z",
  "agents": [
    {
      "agent": "m16",
      "channel": "m16",
      "display_name": "Agent M16",
      "state": "working",
      "last_seen_at": "2027-01-01T11:59:58Z",
      "current_task": {
        "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
        "title": "Add lease-fencing regression test",
        "status": "in_progress",
        "priority": 80,
        "blocked": false,
        "started_at": "2027-01-01T11:00:00Z",
        "review_requested_at": null
      },
      "task_counts": {"pending": 1, "assigned": 1, "in_progress": 1, "review": 0, "completed": 3},
      "open_blockers": [],
      "open_reviews": [],
      "approvals": [
        {
          "id": "018f6a60-2a44-7d76-9a8e-11c73b1b2c10",
          "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
          "action_type": "git_commit",
          "status": "pending",
          "commit_sha": null,
          "environment": null,
          "expires_at": "2027-01-02T10:00:00Z"
        }
      ]
    }
  ]
}
```

Errors: `invalid_input`, `unauthenticated`, `forbidden`, `agent_scope_denied`,
`rate_limited`.

### 3.5 `get_next_task`

Roles: `m16_agent`, `m17_agent` (own channel). Mutating (claims a task);
requires `idempotency_key`.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"}
  },
  "required": ["idempotency_key"],
  "additionalProperties": false
}
```

Behaviour:

1. If the agent has a task in `in_progress`, return it with `claimed = false`;
   `agent_state` is `blocked` when the task has an open blocker, otherwise
   `working`.
2. Else if the agent has a task in `review`, return `task = null`,
   `claimed = false`; `agent_state` is `blocked` when the task has an open
   blocker, otherwise `waiting_review`. Do not claim another task until the
   review is decided.
3. Else atomically claim the highest-priority (then oldest) `assigned` task for
   the agent's channel with `FOR UPDATE SKIP LOCKED`, set it to `in_progress`,
   set `started_at`, and return `claimed = true`, `agent_state = "working"`.
4. Else return `task = null`, `claimed = false`, `agent_state = "idle"`.

Within a claim, priority is `priority DESC, created_at ASC, id ASC`.

Output example (claimed task; `task` is `null` when none):

```json
{
  "request_id": "req-71c2e5f8a4d90b3c7e12",
  "agent": "m16",
  "claimed": true,
  "agent_state": "working",
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "channel": "m16",
    "title": "Add lease-fencing regression test",
    "description": "Cover the cancellation and rollback race described in the task note.",
    "acceptance_criteria": "New regression test fails before the fix and passes after it; existing suite stays green.",
    "priority": 80,
    "status": "in_progress",
    "assigned_agent": "m16",
    "blocked": false,
    "created_at": "2026-12-31T09:00:00Z",
    "assigned_at": "2026-12-31T10:00:00Z",
    "started_at": "2027-01-01T11:00:00Z",
    "last_progress": null,
    "open_blockers": [],
    "latest_test_result": null
  }
}
```

Errors: `invalid_input`, `unauthenticated`, `forbidden` (coordinator),
`rate_limited`, `idempotency_conflict`.

### 3.6 `submit_progress`

Roles: channel's own agent. Task must be `in_progress`.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "task_id": {"type": "string", "format": "uuid"},
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"},
    "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
    "percent": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "branch": {"type": "string", "maxLength": 200},
    "commit_sha": {"type": "string", "pattern": "^[0-9a-f]{7,40}$"},
    "files_touched": {
      "type": "array",
      "maxItems": 50,
      "items": {"type": "string", "minLength": 1, "maxLength": 500}
    },
    "tests_run": {"type": "string", "maxLength": 500},
    "next_step": {"type": "string", "maxLength": 1000}
  },
  "required": ["task_id", "idempotency_key", "summary"],
  "additionalProperties": false
}
```

Behaviour: appends a `progress_reports` row with a server-assigned monotonic
`sequence` per task (starting at 1), updates the task's activity timestamp and
`version`, appends a `task_events` row (`progress_submitted`). Task status is
unchanged. `files_touched` items are opaque path strings (no file is opened).

Output example:

```json
{
  "request_id": "req-b6f0d3a98e2c4715ad83",
  "progress": {
    "id": "018f6a61-3b55-7e87-8b9f-22d84c2c3d11",
    "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "sequence": 3,
    "recorded_at": "2027-01-01T12:05:00Z"
  },
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "in_progress",
    "version": 8,
    "last_progress_at": "2027-01-01T12:05:00Z"
  }
}
```

Errors: `invalid_input`, `task_not_found`, `invalid_transition` (task not
`in_progress`), `idempotency_conflict`, `forbidden`, `unauthenticated`,
`rate_limited`.

### 3.7 `submit_test_results`

Roles: channel's own agent. Task must be `in_progress` or `review`.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "task_id": {"type": "string", "format": "uuid"},
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"},
    "command": {"type": "string", "minLength": 1, "maxLength": 500},
    "result": {"type": "string", "enum": ["passed", "failed", "error"]},
    "exit_code": {"type": "integer", "minimum": 0, "maximum": 255},
    "counts": {
      "type": "object",
      "properties": {
        "total": {"type": "integer", "minimum": 1},
        "passed": {"type": "integer", "minimum": 0},
        "failed": {"type": "integer", "minimum": 0},
        "skipped": {"type": "integer", "minimum": 0},
        "errors": {"type": "integer", "minimum": 0}
      },
      "required": ["total", "passed", "failed", "skipped", "errors"],
      "additionalProperties": false
    },
    "duration_seconds": {"type": "number", "minimum": 0, "maximum": 86400},
    "commit_sha": {"type": "string", "pattern": "^[0-9a-f]{7,40}$"},
    "log_excerpt": {"type": "string", "maxLength": 4000},
    "artifact_refs": {
      "type": "array",
      "maxItems": 20,
      "items": {"type": "string", "minLength": 1, "maxLength": 500}
    }
  },
  "required": ["task_id", "idempotency_key", "command", "result", "counts"],
  "additionalProperties": false
}
```

Validation rules (in addition to the schema):

- `counts.total` must equal `passed + failed + skipped + errors`.
- `result = "passed"` requires `failed = 0` and `errors = 0`; if `exit_code` is
  present it must be `0`.
- `result = "failed"` requires `failed ≥ 1`; if `exit_code` is present it must be
  non-zero.
- `result = "error"` requires `errors ≥ 1`; if `exit_code` is present it must be
  non-zero.
- Failures are stored honestly and never converted to passes. `log_excerpt` is
  redacted (bearer tokens, `sbr_` tokens, JWTs, `secret=`/`token=` patterns) and
  truncated to 4 000 characters before storage.

Output example:

```json
{
  "request_id": "req-4a8d1e6c3b7f9520ce46",
  "test_result": {
    "id": "018f6a62-4c66-7f98-9c0a-33e95d3d4e22",
    "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "result": "passed",
    "recorded_at": "2027-01-01T12:10:00Z"
  },
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "in_progress",
    "version": 9
  }
}
```

Errors: `invalid_input`, `task_not_found`, `invalid_transition`,
`idempotency_conflict`, `forbidden`, `unauthenticated`, `rate_limited`.

### 3.8 `request_code_review`

Roles: channel's own agent. Task must be `in_progress`.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "task_id": {"type": "string", "format": "uuid"},
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"},
    "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
    "repository": {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"},
    "commit_sha": {"type": "string", "pattern": "^[0-9a-f]{7,40}$"},
    "branch": {"type": "string", "maxLength": 200},
    "files": {
      "type": "array",
      "maxItems": 50,
      "items": {"type": "string", "minLength": 1, "maxLength": 500}
    }
  },
  "required": ["task_id", "idempotency_key", "summary", "repository", "commit_sha"],
  "additionalProperties": false
}
```

Guards and behaviour:

- Task must be `in_progress`, otherwise `invalid_transition`.
- Any open blocker on the task → `conflict`, `details.reason = "open_blocker"`.
- No test result for the task with `commit_sha` equal to the review's
  `commit_sha` → `conflict`, `details.reason = "tests_not_recorded_for_commit"`.
  A test result recorded without `commit_sha` does not satisfy this guard.
- An existing `requested` review on the task → `conflict`,
  `details.reason = "review_already_open"`.
- On success: task moves `in_progress → review`, `review_requested_at` is set, a
  `reviews` row is inserted with status `requested`, and a `review_requested`
  event is appended.

Output example:

```json
{
  "request_id": "req-e29c5b8f1d6a4e730bc9",
  "review": {
    "id": "018f6a63-5d77-7a09-ad1b-44fa6e4e5f33",
    "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "requested",
    "repository": "BinaryLoops/sentinal",
    "commit_sha": "da7d922",
    "branch": "feature/agent-bridge",
    "summary": "Adds the lease-fencing regression test and confirms the suite is green.",
    "created_at": "2027-01-01T12:20:00Z"
  },
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "review",
    "version": 10,
    "review_requested_at": "2027-01-01T12:20:00Z"
  }
}
```

Errors: `invalid_input`, `task_not_found`, `invalid_transition`, `conflict`,
`idempotency_conflict`, `forbidden`, `unauthenticated`, `rate_limited`.

### 3.9 `report_blocker`

Roles: channel's own agent. Task must be `in_progress` or `review`.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "task_id": {"type": "string", "format": "uuid"},
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"},
    "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
    "needs": {"type": "string", "enum": ["clarification", "access", "dependency", "environment", "other"]},
    "summary": {"type": "string", "minLength": 1, "maxLength": 500},
    "details": {"type": "string", "maxLength": 4000}
  },
  "required": ["task_id", "idempotency_key", "severity", "needs", "summary"],
  "additionalProperties": false
}
```

Behaviour: inserts an open blocker, appends a `blocker_reported` event, and
leaves the task's five-state status unchanged (a task in `review` stays in
`review`; the agent's derived `state` becomes `blocked`). No automatic
resolution; only an `admin` resolves it on the control plane.

Output example:

```json
{
  "request_id": "req-07d5a3f9c8e2b614da5f",
  "blocker": {
    "id": "018f6a64-6e88-7b1a-be2c-55ab7f5f6044",
    "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "open",
    "severity": "high",
    "needs": "access",
    "created_at": "2027-01-01T12:30:00Z"
  },
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "in_progress",
    "blocked": true,
    "version": 11
  }
}
```

Errors: `invalid_input`, `task_not_found`, `invalid_transition`,
`idempotency_conflict`, `forbidden`, `unauthenticated`, `rate_limited`.

### 3.10 `request_approval`

Roles: channel's own agent. Creates an approval gate; never approves it.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "task_id": {"type": "string", "format": "uuid"},
    "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"},
    "action_type": {"type": "string", "enum": ["git_commit", "git_merge", "deploy"]},
    "repository": {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"},
    "branch": {"type": "string", "maxLength": 200},
    "target_branch": {"type": "string", "maxLength": 200},
    "environment": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{1,39}$"},
    "commit_sha": {"type": "string", "pattern": "^[0-9a-f]{7,40}$"},
    "justification": {"type": "string", "minLength": 1, "maxLength": 4000},
    "plan_summary": {"type": "string", "minLength": 1, "maxLength": 4000}
  },
  "required": ["task_id", "idempotency_key", "action_type", "repository", "justification", "plan_summary"],
  "additionalProperties": false
}
```

Action-type rules:

| `action_type` | Task status required | Required fields | Fields that must be absent | Preconditions |
|---|---|---|---|---|
| `git_commit` | `in_progress` | `repository`, `branch` | `target_branch`, `environment` | None |
| `git_merge` | `completed` | `repository`, `branch`, `target_branch`, `commit_sha` | `environment`; `branch != target_branch` | Approved review for the same task, `repository` and `commit_sha`, else `review_required` |
| `deploy` | `completed` | `repository`, `commit_sha`, `environment` | `target_branch` | Approved review for the same task, `repository` and `commit_sha` (else `review_required`), **and** an `approved` or `consumed`, unexpired `git_merge` approval for the same task, `repository` and `commit_sha` (else `conflict`, `details.reason = "merge_approval_required"`) |

Additional rules:

- Wrong task status for the action type → `invalid_transition`.
- A `pending` or unexpired `approved` approval already exists for the same task,
  action type and target fingerprint → `conflict`,
  `details.reason = "approval_already_open"`, `details.existing_approval_id`.
- `expires_at = requested_at + BRIDGE_APPROVAL_DEFAULT_TTL_HOURS` (24 h default,
  capped at `BRIDGE_APPROVAL_MAX_TTL_HOURS`, 168 h). The client cannot set expiry.
- `target_fingerprint = HMAC-SHA-256(BRIDGE_APPROVAL_FINGERPRINT_KEY, canonical(task_id, action_type, repository, branch, target_branch, environment, commit_sha))`
  with absent fields canonicalised as `null`. The fingerprint key is separate from
  `BRIDGE_AUDIT_HMAC_KEY` and each row records `fingerprint_key_version`, the
  version of the key that computed it. The fingerprint is stored and never
  returned by the API.

Output example:

```json
{
  "request_id": "req-58e1c7b2d4f69a038b7d",
  "approval": {
    "id": "018f6a65-7f99-7b2b-8f3d-66bc80607155",
    "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "action_type": "git_merge",
    "status": "pending",
    "repository": "BinaryLoops/sentinal",
    "branch": "feature/agent-bridge",
    "target_branch": "main",
    "environment": null,
    "commit_sha": "da7d922",
    "review_id": "018f6a63-5d77-7a09-ad1b-44fa6e4e5f33",
    "prior_approval_id": null,
    "requested_at": "2027-01-01T12:40:00Z",
    "expires_at": "2027-01-02T12:40:00Z",
    "decided_at": null,
    "decision_note": null,
    "consumed_at": null
  },
  "task": {
    "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
    "status": "completed",
    "version": 12
  }
}
```

Errors: `invalid_input`, `task_not_found`, `invalid_transition`,
`review_required`, `conflict`, `idempotency_conflict`, `forbidden`,
`unauthenticated`, `rate_limited`.

### 3.11 Tool-by-state matrix

| Tool | `pending` | `assigned` | `in_progress` | `review` | `completed` |
|---|---|---|---|---|---|
| `get_agent_status` | n/a (read) | n/a | n/a | n/a | n/a |
| `get_next_task` | never claimed | claim → `in_progress` | returns current task | returns `null` (`waiting_review`) | not returned |
| `submit_progress` | `invalid_transition` | `invalid_transition` | allowed | `invalid_transition` | `invalid_transition` |
| `submit_test_results` | `invalid_transition` | `invalid_transition` | allowed | allowed | `invalid_transition` |
| `request_code_review` | `invalid_transition` | `invalid_transition` | allowed (with guards) | `invalid_transition` | `invalid_transition` |
| `report_blocker` | `invalid_transition` | `invalid_transition` | allowed | allowed | `invalid_transition` |
| `request_approval` | `invalid_transition` | `invalid_transition` | `git_commit` only | `invalid_transition` | `git_merge`, `deploy` only |

## 4. Human control plane (`/admin/v1`)

All endpoints require a bearer credential in the `admin` or `approver` role as
listed; wrong surface or role returns `403 forbidden`. All `POST` endpoints
require the `Idempotency-Key` header. Error responses use the envelope in section
3.1 with the HTTP status from the table in section 3.2.

### 4.1 Tasks

Task object:

```json
{
  "id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
  "channel": "m16",
  "title": "Add lease-fencing regression test",
  "description": "Cover the cancellation and rollback race described in the task note.",
  "acceptance_criteria": "New regression test fails before the fix and passes after it; existing suite stays green.",
  "priority": 80,
  "status": "pending",
  "assigned_agent": null,
  "version": 1,
  "created_at": "2026-12-31T09:00:00Z",
  "updated_at": "2026-12-31T09:00:00Z",
  "assigned_at": null,
  "started_at": null,
  "review_requested_at": null,
  "completed_at": null
}
```

- `POST /admin/v1/tasks` — role `admin`. Body
  `{"channel":"m16","title":"…","description":"…","acceptance_criteria":"…","priority":50}`
  with `title` 1–200, `description` and `acceptance_criteria` 1–4000, `priority`
  0–100 optional (default 50). Creates a `pending` task. Returns `201` with the
  task object.
- `GET /admin/v1/tasks` — roles `admin`, `approver`. Filters `channel`, `status`,
  `assigned_agent`; pagination. Returns a page of task objects ordered
  `created_at DESC, id DESC`. Default view is all statuses.
- `GET /admin/v1/tasks/{id}` — roles `admin`, `approver`. Returns:

  ```json
  {
    "task": {"...": "task object"},
    "latest_progress": {"sequence": 3, "summary": "…", "percent": 80, "recorded_at": "…"},
    "latest_test_results": [{"id": "…", "result": "passed", "commit_sha": "da7d922", "recorded_at": "…"}],
    "blockers": [{"id": "…", "status": "open", "severity": "high", "needs": "access", "summary": "…"}],
    "reviews": [{"id": "…", "status": "requested", "commit_sha": "da7d922"}],
    "approvals": [{"id": "…", "action_type": "git_merge", "status": "pending"}]
  }
  ```

  Lists are newest first and capped at 20 items; `latest_progress` may be `null`.
- `POST /admin/v1/tasks/{id}/assign` — role `admin`. Body `{"agent":"m16"}`;
  `agent` must be the channel's agent, otherwise `invalid_input`. Allowed when
  the task is `pending` (→ `assigned`) or `assigned` (reassignment within the
  same channel); other states → `invalid_transition`. Returns `200` with the task.
- `POST /admin/v1/tasks/{id}/unassign` — role `admin`. Body `{}`. Only
  `assigned → pending`; otherwise `invalid_transition`. Returns `200` with the
  task.

### 4.2 Reviews

Review object:

```json
{
  "id": "018f6a63-5d77-7a09-ad1b-44fa6e4e5f33",
  "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
  "channel": "m16",
  "submitted_by_agent": "m16",
  "status": "requested",
  "repository": "BinaryLoops/sentinal",
  "branch": "feature/agent-bridge",
  "commit_sha": "da7d922",
  "summary": "Adds the lease-fencing regression test.",
  "files": ["backend/tests/test_execution_fencing.py"],
  "created_at": "2027-01-01T12:20:00Z",
  "decided_by": null,
  "decided_at": null,
  "decision_note": null
}
```

- `GET /admin/v1/reviews` — roles `admin`, `approver`. Filters `status`
  (`requested`, `approved`, `changes_requested`, `all`), `channel`, `task_id`;
  pagination. Ordered `created_at DESC`. Default is `status=requested`; pass
  `status=all` for every review.
- `POST /admin/v1/reviews/{id}/decision` — role `approver` only. Body
  `{"decision":"approved"|"changes_requested","note":"…"}`; `note` is 1–4000
  and is required when `decision = "changes_requested"`, optional for
  `approved`. Rules:
  - review must be `requested` and its task must be `review`, else `conflict`
    with `details.reason = "active_review_exists"` (or `invalid_transition` if
    the review is already decided);
  - `approved` → review `approved`, task `completed`, `completed_at` set;
  - `changes_requested` → review `changes_requested`, task `in_progress`,
    `review_requested_at` cleared, so the agent can resume and request a new
    review later;
  - decider is recorded from the credential; agents and coordinators have no
    access to this endpoint.
  Returns `200 {"review": <review>, "task": <task>}`.

### 4.3 Blockers

Blocker object:

```json
{
  "id": "018f6a64-6e88-7b1a-be2c-55ab7f5f6044",
  "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
  "channel": "m16",
  "agent": "m16",
  "severity": "high",
  "needs": "access",
  "summary": "Need a read-only token for the staging deploy logs.",
  "details": "The current token returns 403 on the logs endpoint.",
  "status": "open",
  "created_at": "2027-01-01T12:30:00Z",
  "resolved_by": null,
  "resolved_at": null,
  "resolution_note": null
}
```

- `GET /admin/v1/blockers` — roles `admin`, `approver`. Filters `status`
  (`open`, `resolved`, `all`), `channel`, `task_id`; pagination. Ordered
  `created_at DESC`. Default is `status=open`; pass `status=all` for every
  blocker.
- `POST /admin/v1/blockers/{id}/resolve` — role `admin`. Body
  `{"resolution_note":"…"}` (1–4000, required). Only `open → resolved`; a second
  resolve returns `invalid_transition`. Appends a `blocker_resolved` task event.
  Returns `200` with the blocker object.

### 4.4 Approvals

Approval object:

```json
{
  "id": "018f6a65-7f99-7b2b-8f3d-66bc80607155",
  "task_id": "018f6a52-7c1e-7c3a-9b1e-4f6f2c9d1a01",
  "channel": "m16",
  "agent": "m16",
  "action_type": "git_merge",
  "status": "pending",
  "target": {
    "repository": "BinaryLoops/sentinal",
    "branch": "feature/agent-bridge",
    "target_branch": "main",
    "environment": null,
    "commit_sha": "da7d922"
  },
  "justification": "Regression test and fix are reviewed and the suite is green.",
  "plan_summary": "Fast-forward merge of commit da7d922 into main; no migrations.",
  "review_id": "018f6a63-5d77-7a09-ad1b-44fa6e4e5f33",
  "prior_approval_id": null,
  "requested_by_agent": "m16",
  "requested_at": "2027-01-01T12:40:00Z",
  "expires_at": "2027-01-02T12:40:00Z",
  "decided_by": null,
  "decided_at": null,
  "decision_note": null,
  "consumed_at": null,
  "consumed_by": null,
  "consumption_outcome": null,
  "consumption_evidence_ref": null,
  "consumed_result_commit_sha": null
}
```

- `GET /admin/v1/approvals` — roles `admin`, `approver`. Filters `status`
  (`pending`, `approved`, `denied`, `expired`, `consumed`, `all`),
  `action_type`, `channel`, `task_id`; pagination. Ordered `created_at DESC`.
  Default is `status=pending`; pass `status=all` for every approval.
- `POST /admin/v1/approvals/{id}/decision` — role `approver` only. Body
  `{"decision":"approved"|"denied","note":"…"}`; `note` 1–4000, required for
  `denied`, optional for `approved`. Rules:
  - only a `pending` approval can be decided; otherwise `invalid_transition`;
  - if `expires_at <= now` the approval is atomically set to `expired` and the
    request returns `409 approval_expired`;
  - the deciding principal must differ from the requester (always true for
    agents in v1; a violation returns `403 forbidden`);
  - the target fingerprint is recomputed from the stored fields and compared with
    the stored fingerprint; mismatch returns `conflict` with
    `details.reason = "target_fingerprint_mismatch"`;
  - `approved` and `denied` are terminal; the decider identity and timestamp are
    recorded.
  Returns `200` with the approval object.
- `POST /admin/v1/approvals/{id}/consume` — roles `admin`, `approver`. Body:

  ```json
  {
    "outcome": "executed",
    "evidence_ref": "https://github.com/BinaryLoops/sentinal/pull/123",
    "result_commit_sha": "e1646cb",
    "target": {
      "repository": "BinaryLoops/sentinal",
      "branch": "feature/agent-bridge",
      "target_branch": "main",
      "environment": null,
      "commit_sha": "da7d922"
    }
  }
  ```

  `outcome` is `executed` or `failed`; `evidence_ref` is 1–500;
  `result_commit_sha` is optional and validated as a commit SHA. `target` uses
  the same required/absent fields as the approval's action type. Rules:
  - approval must be `approved` and unexpired, else `invalid_transition` or
    `approval_expired` (which transitions it to `expired`);
  - the fingerprint of the supplied `target` is recomputed and must equal the
    stored fingerprint, else `conflict` with
    `details.reason = "target_fingerprint_mismatch"`;
  - consumes the approval exactly once under a row lock:
    `approved → consumed`, with `consumed_by`, `consumed_at`, outcome and
    evidence recorded; a second consume returns `invalid_transition`;
  - `outcome = "failed"` still consumes the approval; a retry requires a new
    request and a new decision.
  Returns `200` with the approval object.

### 4.5 Credentials (agent credentials only)

Credential metadata object (never includes the hash or secret):

```json
{
  "id": "018f6a66-8a00-7c3c-9a4e-77cd91718266",
  "key_id": "k3x9m2p7q1ab",
  "agent": "m16",
  "principal_key": "agent:m16",
  "credential_type": "agent_bearer",
  "label": "m16 primary",
  "state": "active",
  "created_at": "2027-01-01T08:00:00Z",
  "expires_at": null,
  "revoked_at": null,
  "last_used_at": "2027-01-01T12:00:00Z",
  "replaced_by": null
}
```

`state` is derived: `revoked` when `revoked_at <= now`, `expired` when
`expires_at <= now`, else `active`.

- `GET /admin/v1/credentials` — role `admin`. Returns agent credentials only
  (M16/M17 and their rotation history) as a page ordered `created_at DESC`.
  Human credentials are never listed over HTTP.
- `POST /admin/v1/credentials` — role `admin`. Body
  `{"agent":"m16","label":"m16 primary"}` (`label` optional 1–100). If an active
  credential already exists for that agent → `conflict` with
  `details.reason = "credential_already_active"` (use rotate). Otherwise creates
  the credential and returns `201`:

  ```json
  {
    "credential": {"...": "metadata object"},
    "token": "sbr_k3x9m2p7q1ab_<43 base64url chars>"
  }
  ```

  The token is shown this one time; the response has `Cache-Control: no-store`.
- `POST /admin/v1/credentials/{id}/rotate` — role `admin`. Body
  `{"overlap_hours": 4}` (integer 0–24, default 4). Only `agent_bearer`
  credentials; other types → `conflict` with
  `details.reason = "human_credential_not_manageable"`. The target must be the
  newest active credential for that agent; a credential that has already been
  superseded (`replaced_by` is set) returns `invalid_transition`. Creates a new
  credential for the same agent, sets `replaced_by` on the old row, and sets the
  old row's `revoked_at = now + overlap_hours` (so `overlap_hours = 0` revokes it
  immediately). Any earlier superseded credential still inside its overlap window
  is revoked immediately, so at most two credentials are active at once. Returns
  `201`:

  ```json
  {
    "credential": {"...": "new credential metadata"},
    "token": "sbr_<new key_id>_<secret>",
    "previous_credential": {"id": "<old id>", "effective_until": "2027-01-01T16:00:00Z"}
  }
  ```

- `POST /admin/v1/credentials/{id}/revoke` — role `admin`. Body `{}`. Only
  `agent_bearer` credentials. Sets `revoked_at = now` (immediate, even inside a
  rotation overlap) and returns `200` with the metadata. Revoking an
  already-revoked credential returns `200` with the existing record (no change).

### 4.6 Audit read

- `GET /admin/v1/audit` — roles `admin`, `approver`. Filters `action`,
  `principal_id`, `task_id`, `from`, `to` (ISO-8601); pagination; ordered
  `id DESC`. Returns a page of audit entries with `id`, `occurred_at`,
  `request_id`, `principal_id`, `principal_role`, `surface`, `action`,
  `channel_key`, `task_id`, `resource_type`, `resource_id`, `outcome`,
  `details` (redacted). `prev_hash` and `entry_hash` are omitted from the API.
  No endpoint updates or deletes audit rows.

### 4.7 Control-plane conventions that are not endpoints

- Expiry is applied lazily: an approval past `expires_at` that is read in a
  decision or consumption is transitioned to `expired` in that transaction; the
  list endpoint also reports `expired` for rows past `expires_at` even before a
  write. No background scheduler is required in v1.
- Admin list endpoints never include code excerpts, token hashes, secrets or raw
  request bodies.

## 5. Local bootstrap CLI (not HTTP)

Run on the bridge host with database owner/migrator access; not reachable over
the network:

| Command | Purpose |
|---|---|
| `bridge-admin migrate` | Apply bridge-only Alembic migrations with the migrator role |
| `bridge-admin bootstrap-admin --name <name>` | Create an `admin` principal, seed the two channels and agents if absent, and print the admin token once |
| `bridge-admin bootstrap-approver --name <name>` | Create an `approver` principal and print its token once |
| `bridge-admin pair-coordinator` | Print a single-use 10-minute pairing code for the OAuth consent page |
| `bridge-admin audit verify` | Recompute the audit hash chain, selecting each row's verification key by its recorded `key_version`, and exit non-zero on the first mismatch |
| `bridge-admin purge-idempotency` | Delete expired idempotency records (explicit, not scheduled) |
| `bridge-admin revoke-operator <principal>` | Revoke all operator credentials for a human principal (host access required); the principal is re-issued a credential only with `bootstrap-admin` / `bootstrap-approver`. There is no operator rotation or revocation over HTTP |

The CLI shares the bridge package and configuration; it never prints secrets
other than the one-time token it was asked to mint, and it does not log them.

## 6. Health and readiness

Unauthenticated; internal network only (not routed by the public proxy).

`GET /health` — liveness only, no database access:

```json
{
  "status": "ok",
  "service": "sentinel-agent-bridge",
  "version": "0.1.0",
  "timestamp": "2027-01-01T12:00:00Z"
}
```

HTTP `200` when the process is serving.

`GET /health/ready` — readiness: database reachable and schema at the packaged
head revision.

```json
{
  "status": "ready",
  "checks": {
    "database": {"status": "ok"},
    "schema": {"status": "ok", "current_revision": "0001_bridge_initial", "expected_revision": "0001_bridge_initial"}
  },
  "timestamp": "2027-01-01T12:00:00Z"
}
```

HTTP `200` when ready, `503` with `"status": "not_ready"` and failing checks set
to `{"status": "error"}` when not. Neither endpoint returns a connection string,
driver error text, stack trace or token data.

## 7. Limits and validation

| Limit | Value |
|---|---|
| MCP tool arguments | ≤ 32 KiB JSON (`BRIDGE_MAX_TOOL_ARGUMENT_BYTES`); larger → `payload_too_large` |
| HTTP body at proxy | ≤ 64 KiB; larger → `413` |
| JSON depth | ≤ 8; deeper → `invalid_input` |
| Title / summary / details caps | Title 200, summary (progress/review) 2 000, blocker summary 500, details/justification/plan 4 000, log excerpt 4 000, identifiers/paths 500 |
| Array caps | `files_touched` / `files` 50, `artifact_refs` 20 |
| Admin list `limit` | 1–100, default 50 |
| Rate limit | Per credential 120 requests/minute default (`BRIDGE_RATE_LIMIT_PER_MINUTE`); `429` with `Retry-After` |
| OAuth pairing attempts | Per pairing code: 5 failed `POST /oauth/authorize` submissions invalidate the code (`BRIDGE_OAUTH_PAIRING_MAX_ATTEMPTS`); per source address: 10 pairing submissions per 15 minutes (`BRIDGE_OAUTH_PAIRING_RATE_LIMIT_PER_15_MIN`) and 60 requests to `/oauth/authorize` (GET or POST) per minute (`BRIDGE_OAUTH_AUTHORIZE_RATE_LIMIT_PER_MINUTE`), enforced at the proxy; `429` with `Retry-After` |
| Request timeout | Database statement timeout 5 s; request timeout 15 s at the proxy |

## 8. Versioning and compatibility

- The contract version is `bridge.v1`; the server reports it in the MCP
  `initialize` server info (`bridgeContractVersion: "1"`).
- Within v1, additive changes are allowed: new optional output fields, new
  `details` keys, new reason codes and new admin list filters. Existing fields,
  enum values, tool names and error codes are not removed or given different
  meanings.
- Breaking changes require a new contract major version (`bridge.v2`) and a
  migration section in this document; a phase of dual-serving or a maintenance
  window is decided before the change.
- The MCP protocol revision is negotiated per the MCP specification; clients
  must ignore unknown response fields.
- Phase 1 freezes: the pinned MCP protocol revision and SDK version, exact
  `bridgeContractVersion` server-info key placement, and the schema test fixtures
  derived from this document.

## 9. Not in this contract (by design)

- No MCP tools for task creation/assignment, review decisions, approval
  decisions, blocker resolution, credential management, auditing or deletion.
- No anonymous mode, no DCR endpoint, no static API key for ChatGPT.
- No bridge-executed git, merge, deploy or shell action.
- No SENTINEL application endpoints; the bridge never calls or proxies them.
