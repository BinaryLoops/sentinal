# Milestone 16 — REST API specification

Status: **design complete; implementation not started.** No M16 route exists in
the codebase yet.

Base path: `/api/v1/reliability` (router `backend/app/api/v1/reliability.py`,
`APIRouter(prefix="/reliability", tags=["reliability"])`, included from
`backend/app/api/v1/__init__.py`). Schemas live in
`backend/app/schemas/reliability.py`.

This contract is normative for Phase 2. Behaviour definitions are in
[milestone-16-design.md](milestone-16-design.md); columns are in
[milestone-16-data-model.md](milestone-16-data-model.md).

## Conventions

- **Auth:** bearer JWT via `CurrentUser` (`backend/app/api/deps.py`), same as
  every existing endpoint.
- **Tenancy:** every request is scoped to the caller's active organisation;
  ids from another organisation return `404 not_found`.
- **Permissions:** each endpoint has exactly one required permission, registered
  in `ROUTE_POLICY` (`backend/app/security/route_policy.py`) as
  `reliability.<endpoint_function_name>`. The deny-by-default enforcement in
  `backend/app/security/enforcement.py` rejects unregistered endpoints.
- **Errors:** existing envelope from `backend/app/core/exceptions.py`:
  `{"error": {"code": "...", "message": "...", "details": {...}}}`.
- **Lists:** `Page[T]` (`backend/app/schemas/common.py`):
  `{"items": [...], "total": int, "limit": int, "offset": int}`, query params
  `limit` (1–200, default 50) and `offset` (>= 0).
- **Timestamps:** ISO-8601 UTC with `Z`/`+00:00` in responses; requests accept
  ISO-8601 with timezone, naive values are rejected (`422`).
- **Idempotency:** every non-GET endpoint marked **Idem** below accepts the
  `Idempotency-Key` HTTP header (1–160 chars, `[A-Za-z0-9_.:-]+`). The value is
  stored on the created record or transition. A replay of the same key by the
  same organisation returns the original response (`200`/`201`) without
  re-applying the mutation. The same key with different request parameters
  returns `409 idempotency_conflict`. State-transition endpoints also accept
  `idempotency_key` in the JSON body as a fallback (M15 command mutation
  pattern). For endpoints without a natural created row (`approve`, `retire`,
  `pause`, `resume`, `cancel`, `start`), the key is persisted in an
  `Idempotency-Key` echo on the transition response? Decision: transitions are
  naturally idempotent on their target state (repeating `pause` on a paused
  execution returns `200` with `"already_in_state": true`); for them the header
  is accepted and compared with the last transition key stored in the
  response-only `last_idempotency_key` column on the parent row
  (`recovery_executions`, `recovery_drills`, `backup_runs`, `dr_plans`,
  `recovery_plans`). Creating transitions (POST create, record, verify,
  restore) use the unique `idempotency_key` column as described in the data
  model.
- **Optimistic locking:** `PUT` updates on versioned resources require
  `expected_version`; mismatch returns `409 conflict` with
  `details: {"expected_version": n, "current_version": m}`.
- **Secret hygiene:** request validation rejects URI userinfo, credential-like
  keys in JSON blobs and payloads over the documented limits.

### Error catalogue

| HTTP | `error.code` | When |
|---|---|---|
| 400 | `bad_request` | Invalid cron expression, unknown timezone, invalid step DAG (cycle/missing dependency), malformed time range |
| 401 | `unauthorized` | Missing/invalid token |
| 403 | `forbidden` | Missing permission; separation-of-duties violation (author approving own DR plan, requester approving own recovery execution, recorder verifying own backup run without `reliability:approve`) |
| 404 | `not_found` | Resource missing, not in corpus, or belongs to another organisation |
| 409 | `conflict` | Duplicate profile/name, `expected_version` mismatch, invalid state transition (details include `current_status`, `action`), `idempotency_conflict`, experiment precondition failed at start (details: `preconditions` with per-check results) |
| 422 | `validation_error` | Pydantic field errors; `manual_only_v1` (`is_automated: true`); `simulation_only_v1` (`simulated: false` on an experiment); `blast_radius_limit_exceeded` (details: `computed`, `limit`); `graph_too_large` (twin graph > 2,000 nodes or 10,000 edges); evidence > 64 KB; too many steps/services |
| 429 | `rate_limited` | Existing middleware limits |
| 500 | `internal_error` | Unexpected failure (never leaks stack traces) |

State-transition conflicts return `409 conflict` with
`details.current_status` so the client can refresh.

### Common limits

| Field | Limit |
|---|---|
| Name / title | 120 chars (drill title 200) |
| Description / notes | 4,000 chars (`observations`, `resolution_note`, `notes`: 2,000) |
| Evidence / details JSON | 64 KB serialized |
| Steps per recovery plan | 200 |
| Services per DR plan | 100 |
| Propagation paths returned | 50 |
| Artifact/target locator | 1,000 chars, no userinfo |

## Permissions

Add to `Permission` in `backend/app/security/permissions.py`:

| Permission | String | Grants |
|---|---|---|
| `RELIABILITY_READ` | `reliability:read` | All GET endpoints, on-the-fly read-only analyses |
| `RELIABILITY_MANAGE` | `reliability:manage` | Profiles, findings workflow, DR plans (create/edit/submit/retire), backup policies, recovery plans |
| `RELIABILITY_ANALYZE` | `reliability:analyze` | Persisted analysis runs, score computation, generate resilience insights |
| `RELIABILITY_OPERATE` | `reliability:operate` | Record backup runs and verifications, restore validations, create/start/complete drills, create/operate recovery executions, create/start/complete/abort resilience experiments, link findings to incidents |
| `RELIABILITY_APPROVE` | `reliability:approve` | Approve/retire DR plans and recovery plans, approve recovery executions, approve experiments with `approve_required`, SoD override for backup verification |

Role matrix additions (following the existing `_READ_ONLY`, `_OPERATIONS`,
`_SRE_LEAD`, `_RESPONDER` sets):

| Role | New permissions |
|---|---|
| `viewer`, `security_auditor` (via `_READ_ONLY`) | `reliability:read` |
| `operations_engineer` (via `_OPERATIONS`) | `reliability:read`, `reliability:manage`, `reliability:analyze`, `reliability:operate` |
| `sre_lead` (via `_SRE_LEAD`) | all five including `reliability:approve` |
| `incident_responder` (via `_RESPONDER`) | `reliability:read`, `reliability:operate` |
| `org_admin`, `platform_admin` (via `_ADMIN`) | all five |

`reliability:approve` is never implied by `reliability:operate`. Confirm this
matrix with a permission test per role in Phase 2.

## Endpoint catalogue

### Overview and reports

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/overview` | read | no | `reliability_overview` | Posture summary counts, top findings, data gaps, backup and drill status |
| GET | `/reliability/reports/posture` | read | no | `posture_report` | Detailed posture report per service (score, objectives, gaps); JSON only |

`GET /reliability/overview` response `PostureOverview`:

| Field | Type | Notes |
|---|---|---|
| `services_total` | int | active services in org |
| `services_with_profile` | int | |
| `services_without_profile` | int | |
| `services_rto_missing` | int | profiles flagged `is_tier_default` or missing objective |
| `average_score` | float \| null | mean of latest snapshot per service with a snapshot |
| `score_distribution` | object | `{a, b, c, d, f}` counts |
| `open_findings` | object | counts by severity `{critical, high, medium, low, info}` |
| `findings_by_category` | object | counts by category |
| `backup_policies_active` | int | |
| `backups_failing` | int | runs `failed` in last 7 days |
| `verifications_overdue` | int | |
| `dr_plans_approved` | int | |
| `dr_plans_review_overdue` | int | |
| `drills_due` | int | overdue by cadence |
| `last_drill` | object \| null | `{id, title, status, completed_at, objective_met}` |
| `data_gaps` | string[] | top missing-data reasons across services |

### Service reliability profiles

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/profiles` | read | no | `list_profiles` | List profiles; filters `service_id`, `criticality`, `recovery_pattern`, `limit`, `offset` |
| POST | `/reliability/profiles` | manage | yes | `create_profile` | Create profile for a service |
| GET | `/reliability/profiles/{profile_id}` | read | no | `get_profile` | Profile detail with latest score and open findings count |
| PUT | `/reliability/profiles/{profile_id}` | manage | no | `update_profile` | Update; requires `expected_version`; creates version snapshot |
| DELETE | `/reliability/profiles/{profile_id}` | manage | no | `delete_profile` | Delete profile (versions cascade); DR plans keep their own RTO/RPO, so deletion is allowed and audited |
| GET | `/reliability/profiles/{profile_id}/versions` | read | no | `list_profile_versions` | Version history, newest first |
| GET | `/reliability/services/{service_id}/reliability` | read | no | `get_service_reliability` | Consolidated service detail (profile, latest score + subscores, open findings, backup coverage, drills, DR plans, recovery plans) |

`ProfileCreate` / `ProfileUpdate` (PUT replaces all mutable fields):

| Field | Type | Required | Notes |
|---|---|---|---|
| `service_id` | uuid | create only | must exist in org; one profile per service |
| `criticality` | enum `ServiceTier` | no | default: service tier |
| `recovery_pattern` | `RecoveryPattern` | yes | |
| `rto_minutes` | int >= 1 | yes | |
| `rpo_minutes` | int >= 0 | yes | |
| `is_tier_default` | bool | no (default false) | true marks suggested values unconfirmed |
| `slo_id` | uuid \| null | no | SLO must belong to the same service and org |
| `owner` | string(120) | no | |
| `notes` | string(4000) | no | |
| `expected_version` | int | update only | optimistic lock |

`ProfileRead`: all columns plus `service_name`, `latest_score` (object|null),
`open_findings` (int), `version`, `created_at`, `updated_at`.

### Reliability analyses and dependency/failure analysis

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| POST | `/reliability/analyses` | analyze | yes | `run_analysis` | Run and persist an analysis |
| GET | `/reliability/analyses` | read | no | `list_analyses` | List runs; filters `analysis_type`, `service_id`, `status`, `from`, `to`, `limit`, `offset` |
| GET | `/reliability/analyses/{analysis_id}` | read | no | `get_analysis` | Run detail with bounded result |
| GET | `/reliability/dependencies/graph` | read | no | `dependency_graph` | Read-only projection of the twin graph (nodes, edges, counts) for the frontend |
| GET | `/reliability/dependencies/failure-analysis` | read | no | `dependency_failure_analysis` | On-the-fly SPOF, shared dependency, failure-domain concentration, cycle and evidence-gap analysis; query `service_id` or `node_id` |
| GET | `/reliability/dependencies/cascade` | read | no | `dependency_cascade` | Cascade chains and bounded propagation paths; query `start_instance=<node_id>`, `max_depth` (1–8, default 8) |
| GET | `/reliability/dependencies/blast-radius` | read | no | `dependency_blast_radius` | Blast radius impact score and affected services for a node; reuses twin `blast_radius` |

`AnalysisCreate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `analysis_type` | `ReliabilityAnalysisType` | yes | `dependency_graph`, `spof`, `blast_radius`, `cascade`, `failure_domain`, `posture`, `score` |
| `service_id` | uuid \| null | no | required for `posture` restricted to a service, `score` |
| `target_instance` | string(160) \| null | no | twin node id; required for `blast_radius` and `cascade` |
| `failure_domain` | string(160) \| null | no | for `failure_domain` analysis |
| `max_depth` | int 1–8 | no | cascade only, default 8 |
| `persist_findings` | bool | no | default true; `false` computes without writing findings |

`AnalysisRead`: `id`, `analysis_type`, `status`, `service_id`, `target_type`,
`target_ref`, `parameters`, `engine_version`, `inputs_fingerprint`, `result`,
`findings_created`, `findings_updated`, `stale_candidate_count`,
`error_message`, `requested_by`, `started_at`, `completed_at`, `created_at`.

`result` shape for `posture` / `spof`:

```json
{
  "simulated": false,
  "engine_version": "m16-v1",
  "summary": {
    "critical_findings": 2,
    "high_findings": 3,
    "spof_nodes": 1,
    "shared_dependencies": 2,
    "failure_domain_concentrations": 1,
    "cycles": 0,
    "evidence_gaps": 4
  },
  "findings": [
    {
      "fingerprint": "…64 hex…",
      "finding_type": "single_point_of_failure",
      "category": "dependency",
      "severity": "critical",
      "title": "orders-api depends on single node db-primary",
      "target_type": "resource",
      "target_ref": "<twin node id>",
      "service_id": "<uuid>",
      "evidence": {"paths": 1, "replicas": 1, "propagation_probability": 1.0},
      "data_gaps": [],
      "created": true
    }
  ],
  "stale_candidates": [],
  "assumptions": [
    "Propagation probabilities use PROPAGATION_PROBABILITY defaults unless the twin edge overrides them.",
    "Missing replica metadata is reported as an evidence gap, not as a confirmed single point of failure."
  ]
}
```

`cascade` result shape: `{start_instance, chains: [...], paths: [{nodes:
[...], probability: 0.81}], affected_services: [{service_id, name,
probability, impact_score}], truncated: bool, assumptions: [...]}`.

`failure-analysis` result shape: `{nodes: [...], single_points_of_failure:
[...], shared_dependencies: [...], failure_domain_concentrations: [...],
cycles: [...], evidence_gaps: [...], data_gaps: [...]}`.

### Findings

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/findings` | read | no | `list_findings` | List; filters `status`, `severity`, `category`, `finding_type`, `service_id`, `target_type`, `source_type`, `limit`, `offset` |
| POST | `/reliability/findings` | manage | yes | `create_finding` | Create a manual finding |
| GET | `/reliability/findings/{finding_id}` | read | no | `get_finding` | Detail with evidence and transitions metadata |
| POST | `/reliability/findings/{finding_id}/acknowledge` | manage | yes | `acknowledge_finding` | `open → acknowledged` |
| POST | `/reliability/findings/{finding_id}/resolve` | manage | yes | `resolve_finding` | → `resolved`; `resolution_note` required |
| POST | `/reliability/findings/{finding_id}/risk-accept` | manage | yes | `risk_accept_finding` | → `risk_accepted`; `reason` and `until` required, `until` in future |
| POST | `/reliability/findings/{finding_id}/reopen` | manage | yes | `reopen_finding` | → `open` |
| POST | `/reliability/findings/{finding_id}/link-incident` | operate | yes | `link_finding_incident` | Append an evidence event to an incident timeline via the command service |

`FindingCreate` (manual only; analysis/scheduler findings are created by
services): `finding_type` (must be a manual-eligible type: `backup_coverage_gap`,
`evidence_gap`, `dr_plan_missing`, `restore_validation_missing`,
`unmonitored_service`, `resilience_control_gap`, `resilience_control_unknown`,
`rto_rpo_objective_missed`, `rpo_exceeds_rto`), `severity`, `title`, `summary`, `target_type`,
`target_ref`, optional `service_id`, `evidence`, `data_gaps`.

Transition bodies: acknowledge `{note?}`; resolve `{resolution_note}`;
risk-accept `{reason, until}`; reopen `{note?}`; link-incident `{incident_id}`.
Transitions on a finding already in the target status return `200` with
`"already_in_state": true`. Invalid transitions return `409`.

`FindingRead`: `id`, `fingerprint`, `finding_type`, `category`, `severity`,
`severity_rationale`, `title`, `summary`, `target_type`, `target_ref`,
`service_id`, `service_name`, `source_type`, `source_id`, `status`,
`evidence`, `data_gaps`, `first_seen_at`, `last_seen_at`, `occurrence_count`,
`acknowledged_by`, `acknowledged_at`, `resolved_by`, `resolved_at`,
`resolution_note`, `risk_accepted_by`, `risk_accepted_at`,
`risk_accepted_until`, `risk_acceptance_reason`, `created_at`, `updated_at`.

### Resilience scores

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| POST | `/reliability/scores/compute` | analyze | yes | `compute_scores` | Compute snapshots for listed services or all eligible services |
| GET | `/reliability/scores` | read | no | `list_scores` | Latest snapshot per service; filters `grade`, `max_score`, `confidence`, `limit`, `offset` |
| GET | `/reliability/scores/services/{service_id}/latest` | read | no | `latest_score` | Latest snapshot for one service |
| GET | `/reliability/scores/services/{service_id}/history` | read | no | `score_history` | Snapshot history; `from`, `to`, `limit`, `offset` |

`ScoreComputeRequest`: `{service_ids?: uuid[], force?: bool}`. Default: all
services with a profile; throttle of one snapshot per service per hour unless
`force: true`.

`ScoreSnapshotRead`: `id`, `service_id`, `service_name`, `method_version`,
`overall_score`, `grade`, `confidence`, `estimate` (always `true`),
`subscores` (`{availability, redundancy, backup_coverage, recovery_readiness,
dependency_resilience, runtime_resilience_controls, observability}`), `weights`
(`{availability: 20, redundancy: 20, backup_coverage: 20,
recovery_readiness: 15, dependency_resilience: 10,
runtime_resilience_controls: 10, observability: 5}`), `inputs`, `data_gaps`,
`trigger`, `computed_at`. Grades: A >= 85, B >= 70, C >= 55, D >= 40, F < 40;
confidence `low` when missing-input weight > 30.

### DR plans

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/dr-plans` | read | no | `list_dr_plans` | List; filters `status`, `service_id`, `recovery_pattern`, `limit`, `offset` |
| POST | `/reliability/dr-plans` | manage | yes | `create_dr_plan` | Create draft plan with services |
| GET | `/reliability/dr-plans/{plan_id}` | read | no | `get_dr_plan` | Detail incl. services, approved version pointer, readiness summary, latest drills |
| PUT | `/reliability/dr-plans/{plan_id}` | manage | no | `update_dr_plan` | Replace mutable fields; `expected_version`; editing an approved plan moves it to `draft` and increments `version` |
| POST | `/reliability/dr-plans/{plan_id}/submit` | manage | yes | `submit_dr_plan` | `draft → in_review` |
| POST | `/reliability/dr-plans/{plan_id}/approve` | approve | yes | `approve_dr_plan` | `in_review → approved`; approver must differ from `author_id`; creates immutable `dr_plan_versions` row |
| POST | `/reliability/dr-plans/{plan_id}/retire` | manage | yes | `retire_dr_plan` | Any non-retired → `retired` |
| GET | `/reliability/dr-plans/{plan_id}/versions` | read | no | `list_dr_plan_versions` | Approved versions, newest first |
| GET | `/reliability/dr-plans/{plan_id}/readiness` | read | no | `dr_plan_readiness` | Gap analysis with level `ready` / `ready_with_gaps` / `not_ready` |

`DRPlanCreate` / `DRPlanUpdate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string(120) | yes | unique per org |
| `description` | string(4000) | no | |
| `recovery_pattern` | `RecoveryPattern` | yes | |
| `primary_site` | string(160) | yes | |
| `recovery_site` | string(160) | yes | |
| `rto_minutes` | int >= 1 | yes | |
| `rpo_minutes` | int >= 0 | yes | |
| `activation_criteria` | string(4000) | no | |
| `runbook_summary` | string(4000) | no | |
| `external_dependencies` | array of `{name, kind, notes}` | no | max 50; validated against credential keys |
| `owner` | string(120) | no | |
| `service_ids` | uuid[] | yes | 1–100 services in org |
| `drill_cadence_days` | int 1–365 | no | default 90 |
| `expected_version` | int | update only | |

`DRPlanRead`: all fields plus `status`, `version`, `approved_version_id`,
`author_id`, `approved_by`, `approved_at`, `review_due_at`, `last_drill_at`,
`retired_at`, `services` (`[{service_id, name, tier, role_in_plan}]`),
`readiness` (`{level, gaps: [{finding_type, severity, service_id, message}]}`).

`approve` body: `{change_summary?: string(500)}`.

### Recovery drills

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/drills` | read | no | `list_drills` | List; filters `status`, `drill_type`, `dr_plan_id`, `service_id`, `from`, `to` |
| POST | `/reliability/drills` | operate | yes | `create_drill` | Create scheduled drill |
| GET | `/reliability/drills/{drill_id}` | read | no | `get_drill` | Detail incl. outcome and evidence |
| POST | `/reliability/drills/{drill_id}/start` | operate | yes | `start_drill` | `scheduled → in_progress`; runs the simulated scenario when `drill_type = failover_simulation` |
| POST | `/reliability/drills/{drill_id}/complete` | operate | yes | `complete_drill` | Set outcome, timestamps, optional RTO/RPO inputs; derive objective |
| POST | `/reliability/drills/{drill_id}/cancel` | operate | yes | `cancel_drill` | `scheduled` or `in_progress` to `cancelled` |

`DrillCreate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `drill_type` | `DrillType` | yes | |
| `title` | string(200) | yes | |
| `dr_plan_id` | uuid \| null | no | if provided, must have an approved version to be pinned |
| `service_id` | uuid \| null | no | defaults to plan's first service |
| `scheduled_for` | datetime | no | |
| `scenario` | object | for `failover_simulation` | `{target_instance: string, fault_kind: string from FAULT_CATALOG, max_depth?: int}` |
| `restore_validation_id` | uuid \| null | no | for `restore_verification` drills; must be an existing validation in org |
| `notes` | string(2000) | no | |

`DrillComplete`:

| Field | Type | Notes |
|---|---|---|
| `status` | enum `passed` \| `failed` \| `inconclusive` | required |
| `started_at`, `completed_at` | datetime | required for `tabletop` and `restore_verification`; simulation drills use their start/stop timestamps |
| `consistent_point_at` | datetime \| null | for RPO; optional |
| `failure_declared_at` | datetime \| null | reference time for RPO; defaults to `started_at` |
| `observations` | string(2000) | required when `failed` |
| `evidence` | object | optional, <= 64 KB |

The server derives `rto_achieved_minutes`, `rpo_achieved_minutes` and
`objective_met`; client-supplied derived values are rejected (`422`).
`objective_met` is `null` unless both values are known.

`DrillRead`: all fields plus `simulated`, `measured_by`, `counts_toward_readiness`
(true only when linked to an approved plan version and completed),
`readiness_note`.

### Backup policies, runs, verifications and restores

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/backups/policies` | read | no | `list_backup_policies` | List; filters `status`, `service_id`, `target_type` |
| POST | `/reliability/backups/policies` | manage | yes | `create_backup_policy` | Create policy |
| GET | `/reliability/backups/policies/{policy_id}` | read | no | `get_backup_policy` | Detail with compliance summary |
| PUT | `/reliability/backups/policies/{policy_id}` | manage | no | `update_backup_policy` | Update with `expected_version`; retention changes recompute `retention_expires_at` for future runs only (documented) |
| POST | `/reliability/backups/policies/{policy_id}/retire` | manage | yes | `retire_backup_policy` | `active` or `paused` to `retired` |
| GET | `/reliability/backups/runs` | read | no | `list_backup_runs` | List; filters `policy_id`, `service_id`, `status`, `verification_state`, `from`, `to` |
| POST | `/reliability/backups/runs` | operate | yes (required) | `record_backup_run` | Record a run (manual or connector sync) |
| GET | `/reliability/backups/runs/{run_id}` | read | no | `get_backup_run` | Detail incl. verifications |
| POST | `/reliability/backups/runs/{run_id}/complete` | operate | yes | `complete_backup_run` | Complete a `scheduled`/`running` run with outcome |
| POST | `/reliability/backups/runs/{run_id}/cancel` | operate | yes | `cancel_backup_run` | `scheduled → cancelled` |
| POST | `/reliability/backups/runs/{run_id}/verifications` | operate | yes | `record_backup_verification` | Append a verification |
| GET | `/reliability/backups/runs/{run_id}/verifications` | read | no | `list_backup_verifications` | Verification history |
| GET | `/reliability/backups/compliance` | read | no | `backup_compliance` | RPO gap, coverage, success ratio and verification compliance per policy |
| GET | `/reliability/backups/restores` | read | no | `list_restore_validations` | List restore validations |
| POST | `/reliability/backups/restores` | operate | yes | `create_restore_validation` | Create/record a restore validation |
| GET | `/reliability/backups/restores/{validation_id}` | read | no | `get_restore_validation` | Detail |
| POST | `/reliability/backups/restores/{validation_id}/complete` | operate | yes | `complete_restore_validation` | Complete with outcome, timestamps and checks |

`BackupPolicyCreate` / `BackupPolicyUpdate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string(120) | yes | unique per org |
| `description` | string(4000) | no | |
| `target_type` | `BackupTargetType` | yes | |
| `twin_resource_id` | uuid \| null | no | must exist in org |
| `service_id` | uuid \| null | no | must exist in org |
| `target_locator` | string(500) | yes | no userinfo; e.g. `s3://bucket/prefix`, `urn:sentinel:asset:orders-db` |
| `connection_id` | uuid \| null | no | must exist in org integration connections |
| `backup_type` | `BackupType` | no | default `full` |
| `schedule_cron` | string(64) | yes | 5-field cron; rejected with `400 bad_request` otherwise |
| `schedule_timezone` | string(64) | yes | IANA name; rejected if unknown |
| `retention_days` | int >= 1 | yes | |
| `keep_minimum_count` | int >= 0 | no | default 0 |
| `rpo_minutes` | int >= 1 | yes | |
| `verification_required` | bool | no | default true |
| `verification_max_age_minutes` | int >= 1 | yes | |
| `encryption_required` | bool | no | default true |
| `grace_minutes` | int 0–1440 | no | default 30 |
| `owner` | string(120) | no | |
| `expected_version` | int | update only | |

`BackupRunRecord`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `policy_id` | uuid | yes | must be active or paused; retired → `409` |
| `status` | `succeeded` \| `failed` \| `running` \| `scheduled` | no | default `succeeded`; `missed`/`expired` are server-only |
| `trigger` | `manual` \| `connector_sync` | no | default `manual`; `schedule` is server-only |
| `scheduled_for` | datetime \| null | no | required when `status = scheduled` |
| `started_at`, `completed_at` | datetime \| null | for succeeded/failed | `completed_at >= started_at` |
| `size_bytes` | int >= 0 \| null | no | |
| `artifact_uri` | string(1000) | for succeeded | opaque locator; no userinfo |
| `checksum_sha256` | string(64) | for succeeded | lowercase hex; uppercase is normalized, invalid → `422` |
| `external_ref` | string(200) | no | |
| `error_code`, `error_message` | string | for failed | |
| `idempotency_key` | string(160) | header preferred | |

`BackupRunRead`: all columns plus `policy_name`, `service_id`,
`service_name`, `verifications` (detail only), `rpo_gap_minutes` (computed for
report views), `simulated` is not applicable (runs are records, not
simulations).

Complete body: `{status: "succeeded"|"failed", started_at?, completed_at,
size_bytes?, artifact_uri?, checksum_sha256?, external_ref?, error_code?,
error_message?}`.

`BackupVerificationCreate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `verification_type` | `BackupVerificationType` | yes | |
| `method` | `BackupVerificationMethod` | yes | |
| `verdict` | `passed` \| `failed` \| `inconclusive` | yes | server may downgrade to `failed` when checksum mismatches |
| `checksum_observed` | string(64) | for `checksum` | mismatch forces `verdict = failed` |
| `details` | object | for non-checksum types | `{checks: [{name, outcome, detail}]}`; outcome in `passed`, `failed` or `inconclusive` |
| `notes` | string(2000) | when `method = manual_attestation` | required |
| `evidence_ref` | string(500) | no | non-secret locator |

Responses: `BackupVerificationRead` plus the parent run's updated
`verification_state`. Run must be `succeeded` (otherwise `409`). Separation of
duties: if `performed_by == run.recorded_by` and the caller lacks
`reliability:approve` and `verdict = passed` → `403 forbidden`.

`RestoreValidationCreate`: `backup_run_id`, `backup_policy_id?`, `drill_id?`,
`service_id?`, `isolated_target` (required, 300 chars), `consistent_point_at?`,
`failure_declared_at?`, `rto_target_minutes?`, `rpo_target_minutes?`,
`validation_checks` (`[{name, outcome, detail}]`). `status` starts `queued` or
`running` if `started_at` is supplied.

`RestoreValidationComplete`: `status` (`passed|failed|inconclusive|aborted`),
`started_at`, `completed_at`, `consistent_point_at?`, `failure_declared_at?`,
`validation_checks`, `results`, `evidence`. Derived RTO/RPO/objective are
returned, not accepted.

`BackupComplianceRead` items: `policy_id`, `policy_name`, `service_id`,
`status`, `rpo_minutes`, `rpo_compliant` (bool|null), `max_gap_minutes`
(float|null), `current_gap_minutes` (float|null), `success_ratio` (float|null),
`runs_in_window`, `last_success_at`, `verification_state_latest`,
`verification_overdue` (bool), `coverage_complete` (bool).

### Recovery plans

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/recovery-plans` | read | no | `list_recovery_plans` | List; filters `status`, `dr_plan_id`, `service_id` |
| POST | `/reliability/recovery-plans` | manage | yes | `create_recovery_plan` | Create plan with steps; validates DAG and computes planned RTO |
| GET | `/reliability/recovery-plans/{plan_id}` | read | no | `get_recovery_plan` | Detail with steps and estimated RTO |
| PUT | `/reliability/recovery-plans/{plan_id}` | manage | no | `update_recovery_plan` | Replace fields and steps; `expected_version`; returns to `draft` if approved |
| POST | `/reliability/recovery-plans/{plan_id}/approve` | approve | yes | `approve_recovery_plan` | `draft → approved`; approver ≠ author; increments `version` |
| POST | `/reliability/recovery-plans/{plan_id}/retire` | manage | yes | `retire_recovery_plan` | → `retired` |

`RecoveryPlanCreate` / `RecoveryPlanUpdate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string(120) | yes | unique per org |
| `description` | string(4000) | no | |
| `dr_plan_id` | uuid \| null | no | must exist in org |
| `service_id` | uuid \| null | no | |
| `estimated_rpo_minutes` | int >= 0 | yes | declared; estimated RTO is computed |
| `activation_conditions` | string(4000) | no | |
| `steps` | array of `StepInput` | yes (>= 1, <= 200) | order is defined by `step_order` |
| `expected_version` | int | update only | |

`StepInput`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `step_order` | int >= 1 | yes | unique in plan |
| `name` | string(160) | yes | |
| `description` | string(4000) | no | |
| `step_type` | `RecoveryStepType` | yes | |
| `depends_on` | int[] | no | list of `step_order` values in the same request (resolved to step ids server-side; avoids client-supplied UUIDs and cycles) |
| `expected_duration_minutes` | int >= 0 | yes | |
| `is_optional` | bool | no | default false |
| `is_automated` | bool | no | must be false in v1 (`422 manual_only_v1`) |
| `assignee_role` | string(64) | no | |
| `required_permission` | string(64) | no | |
| `validation_criteria` | string(2000) | no | required for `verification` steps |
| `linked_remediation_action_id` | uuid \| null | no | must exist in org; reference only |
| `linked_command_template_id` | uuid \| null | no | must exist in org; reference only |
| `captures_data_point` | bool | no | default false |

Validation errors (`400 bad_request`, `details.reason`): `step_order_duplicate`,
`depends_on_unknown`, `depends_on_cycle`, `depends_on_self`,
`step_limit_exceeded`. Response includes `estimated_rto_minutes` (longest DAG
path) and `critical_path` (list of step orders).

### Recovery executions

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/recovery-executions` | read | no | `list_recovery_executions` | List; filters `status`, `incident_id`, `recovery_plan_id`, `drill_id`, `mode` |
| POST | `/reliability/recovery-executions` | operate | yes | `create_recovery_execution` | Create and optionally start a guided execution from an approved plan |
| GET | `/reliability/recovery-executions/{execution_id}` | read | no | `get_recovery_execution` | Detail with pinned snapshot, step executions and rollup |
| POST | `/reliability/recovery-executions/{execution_id}/approve` | approve | yes | `approve_recovery_execution` | `awaiting_approval → in_progress`; approver ≠ `started_by` |
| POST | `/reliability/recovery-executions/{execution_id}/start` | operate | yes | `start_recovery_execution` | `planned → awaiting_approval` (no approve permission) or `in_progress` |
| POST | `/reliability/recovery-executions/{execution_id}/steps/{step_execution_id}/start` | operate | yes | `start_recovery_step` | `ready → in_progress` |
| POST | `/reliability/recovery-executions/{execution_id}/steps/{step_execution_id}/complete` | operate | yes | `complete_recovery_step` | `in_progress` or `ready` to `completed`, `failed` or `skipped`; notes required |
| POST | `/reliability/recovery-executions/{execution_id}/pause` | operate | yes | `pause_recovery_execution` | `in_progress → paused` |
| POST | `/reliability/recovery-executions/{execution_id}/resume` | operate | yes | `resume_recovery_execution` | `paused → in_progress` |
| POST | `/reliability/recovery-executions/{execution_id}/complete` | operate | yes | `complete_recovery_execution` | `in_progress → completed` when all required steps are done |
| POST | `/reliability/recovery-executions/{execution_id}/abort` | operate | yes | `abort_recovery_execution` | any non-terminal → `aborted`; `reason` required |

`RecoveryExecutionCreate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `recovery_plan_id` | uuid | yes | plan must be `approved`; otherwise `409` |
| `mode` | `guided_manual` \| `simulated_drill` | no | default `guided_manual`; `simulated_drill` requires `drill_id` |
| `incident_id` | uuid \| null | no | must exist in org |
| `drill_id` | uuid \| null | no | must exist in org |
| `failure_declared_at` | datetime \| null | no | RTO/RPO reference |
| `notes` | string(2000) | no | |
| `start` | bool | no | default true; when true applies the `planned →` start transition in the same transaction |

The response includes `status` (`awaiting_approval` or `in_progress` when
started), `plan_snapshot`, and `steps` (materialised step executions with
status and `depends_on`). Starting with `incident_id` appends a
`TimelineEventType.recovery` event (`"Recovery execution started"`).

`StepComplete`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `outcome` | `'success'` \| `'failure'` \| `'skipped'` | yes | `skipped` only when `is_optional` |
| `notes` | string(2000) | yes | non-empty |
| `evidence` | object | for `verification` / `evidence_capture` step types | required, <= 64 KB |
| `consistent_point_at` | datetime \| null | optional | for data-point capture steps |
| `idempotency_key` | string(160) | header preferred | |

Completing a step updates dependent steps from `pending`/`blocked` to `ready`.
A `failure` outcome on a required step sets the execution to `failed` and
creates a `recovery_step_failed` finding. A `failure` on an optional step
leaves the execution active and reports the step as `failed`.

`RecoveryExecutionComplete` body: `{consistent_point_at?: datetime,
notes?: string(2000)}`. Returns derived `rto_achieved_minutes`,
`rpo_achieved_minutes`, `objective_met`, and, when `incident_id` is set, the
appended timeline event id.

`RecoveryExecutionRead`: `id`, `recovery_plan_id`, `recovery_plan_name`,
`plan_version`, `mode`, `status`, `incident_id`, `drill_id`, `started_by`,
`approved_by`, `approved_at`, `failure_declared_at`, `started_at`,
`completed_at`, `paused_at`, `paused_reason`, `abort_reason`,
`current_step_id`, `rto_target_minutes`, `rpo_target_minutes`,
`rto_achieved_minutes`, `rpo_achieved_minutes`, `objective_met`, `notes`,
`steps` (`RecoveryStepExecutionRead[]`), `created_at`, `updated_at`.

`RecoveryStepExecutionRead`: `id`, `step_id`, `step_order`, `step_name`,
`step_type`, `depends_on`, `is_optional`, `status`, `outcome`, `started_at`,
`completed_at`, `completed_by`, `attempts`, `notes`, `evidence`.

## Resilience controls, experiments, objectives, insights and evidence

### Service resilience controls

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/services/{service_id}/controls` | read | no | `list_service_controls` | List the control register for a service; filters `control_type`, `assessment_status` |
| POST | `/reliability/services/{service_id}/controls` | manage | yes | `upsert_service_control` | Upsert one control by `(control_type, target_ref)`; records observation, recommendation and optional applied attestation |

`ServiceControlUpsert`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `control_type` | `ResilienceControlType` | yes | one of the nine control types |
| `target_ref` | string(160) | no | empty string for service-wide controls |
| `expectation` | object | no | expected settings; <= 64 KB |
| `observed_value` | object \| null | no | observed runtime value from evidence |
| `observation_source` | `ControlObservationSource` | no | default `unknown`; missing evidence yields `assessment_status: "unknown"`, never `compliant` |
| `evidence` | object | no | evidence reference or attestation; <= 64 KB |
| `recommendation_applied` | bool | no | default `false`; human attestation only |
| `applied_evidence` | object | when `recommendation_applied` is true | external change record; <= 64 KB |
| `expected_version` | int | when the row exists | optimistic locking |

`ServiceControlRead`: `id`, `service_id`, `control_type`, `target_ref`,
`expectation`, `observed_value`, `observation_source`, `assessment_status`
(`unknown` | `gap` | `compliant` | `not_applicable`), `recommendation`,
`recommended_config`, `recommendation_applied`, `applied_by`, `applied_at`,
`applied_evidence`, `evidence`, `assessed_by`, `assessed_at`, `version`,
`created_at`, `updated_at`.

### Resilience experiments (simulation only)

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/experiments` | read | no | `list_experiments` | List; filters `status`, `experiment_type`, `service_id` |
| POST | `/reliability/experiments` | operate | yes | `create_experiment` | Create a draft experiment; `simulated: false` returns `422 simulation_only_v1` |
| GET | `/reliability/experiments/{experiment_id}` | read | no | `get_experiment` | Detail with scope, preconditions, events and recovery verification |
| POST | `/reliability/experiments/{experiment_id}/approve` | approve | yes | `approve_experiment` | `awaiting_approval → approved`; approver ≠ requester |
| POST | `/reliability/experiments/{experiment_id}/start` | operate | yes | `start_experiment` | Verify preconditions and blast-radius limit, then `approved`/`draft → running`; failures are `409`/`422`, nothing runs |
| POST | `/reliability/experiments/{experiment_id}/abort` | operate | yes | `abort_experiment` | Non-terminal → `aborted`; `reason` required; event logged |
| POST | `/reliability/experiments/{experiment_id}/complete` | operate | yes | `complete_experiment` | `running → completed` or `failed`; accepts `create_incident` |
| GET | `/reliability/experiments/{experiment_id}/events` | read | no | `list_experiment_events` | Append-only event log ordered by `seq` |

`ResilienceExperimentCreate`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string(120) | yes | |
| `description` | string(2000) | no | |
| `experiment_type` | `ResilienceExperimentType` | yes | `dependency_outage`, `service_unavailability`, `latency_injection`, `network_partition`, `database_failover_simulation` |
| `fault_kind` | string(32) | yes | must exist in `FAULT_KINDS` and be allowed for the target node type |
| `target_instance` | string(160) | yes | node id in the twin graph |
| `service_id` | uuid \| null | no | must exist in org |
| `dr_plan_id` / `drill_id` | uuid \| null | no | optional links in org |
| `scope` | object | no | computed by the engine at create; frozen at start |
| `preconditions` | array | no | structured checks evaluated at start |
| `blast_radius_limit` | object | yes | `{max_nodes, max_critical_services}` |
| `approval_policy` | `ExperimentApprovalPolicy` | no | default `operate_sufficient_simulation`; `approve_required` routes to `awaiting_approval` |
| `abort_conditions` | array | no | e.g. `{"metric": "affected_critical_services", "op": ">", "value": 2}` |
| `simulated` | bool | yes | must be `true`; `false` → `422 simulation_only_v1` |
| `idempotency_key` | string(160) | header preferred | |

`ExperimentComplete` body: `{status: "completed" | "failed", failure_reason?: string(300), recovery_verified: bool, recovery_verification?: object, create_incident?: bool (default false), incident_severity?: string, notes?: string(2000), idempotency_key?: string(160)}`.
`create_incident: true` on a failed or aborted experiment creates an incident
through the existing incident path with the experiment as source evidence and
appends a timeline event.

`ResilienceExperimentRead`: `id`, `name`, `experiment_type`, `fault_kind`,
`target_instance`, `service_id`, `dr_plan_id`, `drill_id`, `scope`,
`preconditions`, `blast_radius_limit`, `approval_policy`, `status`, `simulated`,
`abort_conditions`, `abort_reason`, `failure_reason`, `requested_by`,
`approved_by`, `approved_at`, `started_at`, `completed_at`, `recovery_verified`,
`recovery_verification`, `evidence`, `created_at`, `updated_at`.

`ExperimentEventRead`: `id`, `experiment_id`, `seq`, `event_type`, `message`,
`data`, `created_at`.

### RTO/RPO objectives

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/objectives` | read | no | `list_objectives` | Objectives vs measured compliance per service; filters `criticality`, `compliance`, `service_id` |
| GET | `/reliability/objectives/services/{service_id}/trend` | read | no | `objective_trend` | Time-ordered achieved/target points with provenance |

`ObjectiveRead`: `service_id`, `service_name`, `criticality`,
`business_function`, `business_impact_description`, `rto_target_minutes`,
`rpo_target_minutes`, `is_tier_default`, `achieved_rto_minutes`,
`achieved_rpo_minutes`, `measurement_source` (`{type, id, at}` \| null),
`compliance` (`met` | `missed` | `unknown`), `gap_minutes` (signed, null when
unknown), `measurement_stale`, `data_gaps`, `profile_updated_at`. Compliance is
computed, never stored; a target with no measurement is `unknown`.

### Resilience insights (advisory)

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/insights` | read | no | `list_insights` | List; filters `insight_type`, `status`, `service_id` |
| POST | `/reliability/insights` | analyze | yes | `generate_insight` | Generate an advisory insight; stores a deterministic fallback when the LLM is unavailable |
| GET | `/reliability/insights/{insight_id}` | read | no | `get_insight` | Detail with deterministic facts, evidence refs, uncertainty and limitations |

`InsightGenerate`: `{insight_type: InsightType, scope_type: "service" |
"resource" | "drill" | "experiment" | "analysis" | "organization",
scope_ref: string(160), service_id?: uuid, idempotency_key?: string(160)}`.

`InsightRead`: `id`, `insight_type`, `status`, `scope_type`, `scope_ref`,
`service_id`, `deterministic_facts`, `evidence`, `narrative`, `recommendations`
(each `{title, rationale, evidence, confidence}`), `uncertainty`,
`limitations`, `partial_evidence`, `ai_generated`, `provider`, `model_label`,
`degraded_reason`, `requested_by`, `completed_at`, `error_message`,
`created_at`, `updated_at`. Insights never mutate findings, scores, plans,
approvals, executions or incidents; evidence entries citing an unknown
reference are dropped and `partial_evidence` becomes `true`.

### Recovery evidence

| Method | Path | Permission | Idem | Endpoint function | Purpose |
|---|---|---|---|---|---|
| GET | `/reliability/evidence` | read | no | `list_evidence` | Unified evidence list across findings, analyses, scores, backups, verifications, restore validations, drills, experiments, recovery executions and insights; filters `entity_type`, `service_id`, `incident_id`, `from`, `to` |

`EvidenceItem`: `entity_type`, `entity_id`, `label`, `summary`, `service_id`,
`incident_id`, `actor`, `occurred_at`, `provenance` (object). Read-only; no
edit or delete endpoint exists for evidence.

## Request examples

Create a reliability profile:

```http
POST /api/v1/reliability/profiles
Authorization: Bearer <token>
Idempotency-Key: prof-orders-api-2026-12-28
Content-Type: application/json

{
  "service_id": "3f2c1a8e-9d1b-4e0a-b2e5-7f6c0d1e2a34",
  "recovery_pattern": "warm_standby",
  "rto_minutes": 30,
  "rpo_minutes": 5,
  "is_tier_default": false,
  "owner": "payments-platform",
  "notes": "Warm standby in eu-west-1; validated quarterly."
}
```

Record a backup run and a verification:

```http
POST /api/v1/reliability/backups/runs
Idempotency-Key: backup-run-policy7-20261228T020000Z
Content-Type: application/json

{
  "policy_id": "c1b2a3d4-0000-4000-8000-000000000007",
  "status": "succeeded",
  "started_at": "2026-12-28T02:00:00Z",
  "completed_at": "2026-12-28T02:14:00Z",
  "size_bytes": 734003200,
  "artifact_uri": "s3://sentinel-backups/orders-db/2026-12-28T020000Z.sql.gz",
  "checksum_sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
}
```

```http
POST /api/v1/reliability/backups/runs/<run_id>/verifications
Idempotency-Key: verify-<run_id>-checksum
Content-Type: application/json

{
  "verification_type": "checksum",
  "method": "connector_check",
  "verdict": "passed",
  "checksum_observed": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
}
```

Create and start a recovery execution linked to an incident:

```http
POST /api/v1/reliability/recovery-executions
Idempotency-Key: rec-exec-inc-9281-v1
Content-Type: application/json

{
  "recovery_plan_id": "5a4b3c2d-0000-4000-8000-000000000011",
  "mode": "guided_manual",
  "incident_id": "9c2877a7-bca0-4a0b-92c5-2c26cf03b77d",
  "failure_declared_at": "2026-12-28T09:12:00Z",
  "notes": "Primary region degraded; following approved runbook."
}
```

Create and start a simulated failover drill:

```http
POST /api/v1/reliability/drills
Idempotency-Key: drill-orders-2026q4
Content-Type: application/json

{
  "drill_type": "failover_simulation",
  "title": "Q4 orders-api warm-standby failover simulation",
  "dr_plan_id": "d0e1f2a3-0000-4000-8000-000000000021",
  "service_id": "3f2c1a8e-9d1b-4e0a-b2e5-7f6c0d1e2a34",
  "scenario": {
    "target_instance": "svc:orders-api",
    "fault_kind": "dependency_failure",
    "max_depth": 4
  }
}
```

## Backwards compatibility and versioning

- All routes are additive under `/api/v1`; no existing endpoint, schema or
  permission changes meaning. Existing consumers of `/sre`, `/twin` and
  `/command` are unaffected.
- `POST /reliability/analyses` and `POST /reliability/scores/compute` return
  `201` for a newly created analysis record; GET endpoints return `200`;
  transition endpoints return `200` even when the target state was already
  reached (`already_in_state: true`).
- Response models add fields in later versions without removing or renaming;
  enum values only grow.
- The API contract in this document should be mirrored into the application's
  live OpenAPI schema (`/docs`) by FastAPI response models; a contract test in
  Phase 2 asserts the registered routes match this catalogue and every route is
  present in `ROUTE_POLICY`.
