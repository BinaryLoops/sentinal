# Milestone 16 — P0 contract confirmation and architecture freeze

Status: **P0 complete — contracts frozen; implementation not started.**

Baseline commit: `cdaffa17bc5e49f674adbcebef6647d7e37f5d46` (branch `main`).
P0 scope: documentation only. No application code, migration, route, schema,
test, frontend or dependency changed. The scaffolding tasks listed under P0 in
the roadmap (five `reliability:*` permission constants and the `app/reliability/`
package skeleton) were not part of this documentation-only P0 and move to P1.
The Phase 1 and Phase 2 documents are preserved apart from status notes synced
during the M16 final engineering review; this document is the normative
contract wherever an earlier document conflicts with it. Each conflict is
recorded as a `CR-*`
entry and applies only through the frozen resolution in this document.

## 1. Frozen invariants and authority

| Contract | Frozen value | Verification |
|---|---|---|
| Tables | 21 tables (no new table; P0 adds columns only, section 5.3) | Data model headings: 21, all with `organization_id` |
| Endpoints | 93 (44 GET, 44 POST, 4 PUT, 1 DELETE) | API spec endpoint rows: 93 unique functions |
| Permissions | 5 (`reliability:read`, `reliability:analyze`, `reliability:operate`, `reliability:manage`, `reliability:approve`) | API spec and design permission tables |
| Workflows | 12 | Technical spec and design: 12 headings each |
| Frontend pages | 10 (`/reliability` and 9 child routes) | Design page table: 10 rows |
| Severity rules | 10 AD entries, 11 PC refinements, 30 risks | Risk register and architecture review |
| Pure engine files | 9 | Technical spec section 5: `scoring.py`, `dependency_analysis.py`, `constants.py`, `backup_checks.py`, `recovery_steps.py`, `controls.py`, `experiments.py`, `rto_rpo.py`, `insights.py` |
| Dependencies | None added | Backend manifest has no M9/metrics/queue dependency added by P0 |
| Safety boundary | No real failover, backup, restore, traffic switch, reconfiguration, chaos or command action | No M16 code calls the execution gateway or a connector mutation; `simulated`/`is_automated` guards in sections 5 and 6 |

Precedence for implementation: this P0 freeze, then the Phase 2 documents, then
the Phase 1 design. A P0 resolution that changes an earlier statement is
explicitly listed in section 4; do not silently pick between conflicting
documents.

## 2. AD decision results

| AD | Result | Confirmation against the repository |
|---|---|---|
| AD-01 | **Confirmed** — M9 is not implemented and M16 does not wait for it | No M9 model, route or service exists under `backend/app`; no M9 module is imported by M16. Docker is not installed on this host, so container deployment remains unverified by AD-01. M16 uses M10–M15 services, the twin and the integration framework only. |
| AD-02 | **Confirmed** — Phase 1 design is the business authority, with the P0 corrections | The 21/93/12/10/5 invariants above hold. Where the technical specification, API spec, roadmap or design disagree, the CR resolution in section 4 wins. |
| AD-03 | **Confirmed with amendment (CR-16)** — retention is implemented by the M16 scheduler | The data-model retention table is now implemented as automated prune steps, not left to manual database work. PC-11 is accepted. |
| AD-04 | **Confirmed with clarification (CR-02)** — no objective is invented; unknown means unmeasured | A profile always declares `rto_minutes >= 1` and `rpo_minutes >= 0` (data model table 1; API `ProfileCreate`). `is_tier_default` marks suggested/not yet confirmed values; it never creates an implicit tier default. "Unknown" readiness applies when a measurement or evidence is absent. |
| AD-05 | **Confirmed** — no observability stack or new metrics dependency | M16 reads state from PostgreSQL, the M13 twin graph and the audit trail. Do not add Prometheus, a queue or a metrics client. |
| AD-06 | **Confirmed** — AI insights reuse M10/M15 LLM configuration | `resolve_llm_config` is at `backend/app/services/ai_investigator.py:146` and `create_llm_client` at `backend/app/services/ai_investigator.py:250`; `prompt_guard`, timeout handling and deterministic fallback remain in that module. No new AI settings or provider are added. |
| AD-07 | **Confirmed** — test database is `TEST_DATABASE_URL` | `backend/tests/conftest.py:5` reads `TEST_DATABASE_URL` and line 15 exports it as `DATABASE_URL` for the test process. Unit tests do not require Docker; PostgreSQL must be reachable locally as documented in `docs/DEVELOPMENT_ENVIRONMENT.md`. |
| AD-08 | **Confirmed** — M16 service organization is frozen | Use the service names and boundaries in technical spec sections 2.1–2.2 and the dependency matrix. `reliability_finding_service` remains folded into `reliability_analysis_service`. No service accepts `organization_id` from a request body. |
| AD-09 | **Confirmed** — graph size guard is a new M16 guard | Existing `backend/app/twin/topology.py` has `build_twin_graph` (line 163), `blast_radius` (line 386) and `cascading_failure` (line 554), but no size limit. M16 adds the guard: more than 2,000 nodes or 10,000 edges returns `422 validation_error` with `details.code = "graph_too_large"` before graph analysis. `FAULT_KINDS` is `backend/app/twin/simulation.py:103`. |
| AD-10 | **Confirmed** — refinements are accepted only through P0 | PC-01 to PC-11 are accepted below; PC-08 and PC-04 carry explicit amendments (CR-05, CR-06, CR-07, CR-12). No other refinement is authorized. |

## 3. PC refinement results

| PC | Result | Frozen effect |
|---|---|---|
| PC-01 | **Accepted** | Use the real `append_timeline` helper at `backend/app/services/command_common.py:201` (supports `source_ref`, timeline event type and idempotency key). References to `append_timeline_event` in the Phase 1 design are historical names; implementation calls `append_timeline`. |
| PC-02 | **Accepted** | `reliability_findings` keeps `resolved_by` and `resolved_at`; resolving sets both, reopening clears both, recurrence/expiry reopens with audit. |
| PC-03 | **Accepted** | `service_reliability_profiles.slo_id` is an FK with `ON DELETE SET NULL`; create/update validates that the SLO belongs to the same service and organisation; reads and bulk queries filter by organisation and SLO id without cross-service leakage. |
| PC-04 | **Accepted, amended by CR-05** | `recovery_drills.simulated` is enforced by the database check `ck_recovery_drills_simulation_only (simulated IS TRUE)` in the P1 migration, even though the data-model section 9 text omitted the constraint; `simulated` is always returned in the API. |
| PC-05 | **Accepted** | Canonical names are the API spec paths and technical spec service/engine names. Backup verification endpoints are `POST /api/v1/reliability/backups/runs/{run_id}/verifications` and `GET /api/v1/reliability/backups/runs/{run_id}/verifications`; the design/roadmap alternatives are superseded. |
| PC-06 | **Accepted** | The connector contract is the existing `Connector` ABC at `backend/app/integrations/framework/contracts.py:221` (`test_connection` etc.). M16 adds no connector, does not call an execution gateway, and records evidence only. |
| PC-07 | **Accepted, clarified by CR-11** | DR activation is a `guided_manual` recovery execution linked through its approved recovery plan to an approved DR plan and a required incident. No new plan status, table or activation endpoint is introduced. |
| PC-08 | **Accepted, amended by CR-06/CR-07/CR-12** | `complete_experiment` (only when the outcome is `failed`) may create an incident in the same transaction as the experiment completion. The incident path uses an internal transaction-participating call into the existing M15 incident service; timeline, evidence and notification rules are frozen in section 4. |
| PC-09 | **Accepted** | Evidence is server-projected from persisted rows and timeline links; responses exclude raw provider content and secrets, cap embedded `evidence` payloads at 64 KB and list evidence at 200 items per page. |
| PC-10 | **Accepted** | Every one of the 93 routes is registered in `ROUTE_POLICY` under `reliability.<endpoint_function>`; enforcement is deny-by-default (`backend/app/security/enforcement.py`). The contract test asserts 93/93 registered routes. |
| PC-11 | **Accepted** | The retention table in the data model is the complete retention contract; the scheduler performs the prune steps described in CR-16 and never deletes retained DR/recovery/experiment history. |

## 4. P0 resolution register (CR log)

| ID | Conflict found | Frozen resolution |
|---|---|---|
| CR-01 | Technical spec 6.1 says there is no profile delete endpoint, while API spec includes `DELETE /reliability/profiles/{profile_id}` and the 93-endpoint count depends on it. | The DELETE endpoint exists and is part of the 93. It requires `reliability:manage`, returns `204 No Content`, deletes the profile and cascades its version rows only; analyses, findings, score snapshots and recovery data remain. The deletion is audited. `Idempotency-Key` is not accepted on PUT/DELETE. |
| CR-02 | AD-04 says a profile can have "no explicit objective", but `ProfileCreate` requires `rto_minutes` and `rpo_minutes`. | Objectives are mandatory on every profile. "Unknown" is used only when measurement/evidence is missing; no tier default is invented. `is_tier_default=true` marks values as suggested/unconfirmed and is surfaced in readiness. |
| CR-03 | API spec leaves an open "Decision:" note about storing `last_idempotency_key` on parent rows, while the data model has `idempotency_key` on only seven tables and no fingerprint column. Technical spec says replay compares a request fingerprint, but no storage exists. | Uniform idempotency contract: all 44 POST endpoints require/honour a key (`Idempotency-Key` header, body `idempotency_key` fallback, 1–160 chars); the 4 PUT and 1 DELETE endpoints do not. Key scope is `(organization_id, endpoint_function, key)`. Storage is the nullable columns and partial unique indexes frozen in section 5.3 (new columns on existing M16 tables only; no new table). Fingerprint is the lowercase SHA-256 hex of the canonical request model (endpoint function plus sorted JSON body after validation, excluding `idempotency_key`). A matching key and fingerprint returns the existing row(s) with `Idempotent-Replayed: true`, no second write and no second notification, using the current committed representation of the affected row(s); a matching key with a different fingerprint returns `409 conflict` with `details.code = "idempotency_conflict"`; a terminal-state retry with a new key returns `409` per the state table. Failed/denied transactions are not cached and may be retried. Concurrent create races use the partial unique index and re-read the winning row; parent transitions lock the row (`SELECT ... FOR UPDATE`). `compute_scores` stores one key/fingerprint per snapshot with a batch-level advisory transaction lock on the key; replay returns the same snapshot set. `upsert_service_control` is idempotent by natural key plus `last_idempotency_key`; no duplicate row can be created. After a profile is deleted its create key is gone and a replay is a new create. |
| CR-04 | API error catalogue uses `400 bad_request` for invalid cron/timezone/DAG/time range and `422` for semantic validation, while technical spec 4.3 puts semantic validation in `422`; testing strategy calls the error shape `{detail}`. | Error shape is the repository `AppError` envelope `{"error": {"code", "message", "details"}}` from `backend/app/core/exceptions.py`. `400 bad_request` is reserved for malformed cron, unknown timezone, invalid step DAG (cycle/missing dependency) and malformed time range (API catalogue). Schema and domain policy validation use `422 validation_error` (including `manual_only_v1`, `simulation_only_v1`, `graph_too_large`, `blast_radius_limit_exceeded`). Create returns `201`; reads and PUT/actions `200`; profile DELETE `204`; state/version/name/idempotency conflicts `409 conflict`; self-approval and missing permissions `403 forbidden` with `details.reason`; missing or cross-tenant ids `404 not_found`; unexpected failures `500 internal_error` without stack traces. |
| CR-05 | PC-04 requires `ck_recovery_drills_simulation_only`, but data model table 9 does not list the check. | The check is part of the P1 migration and the frozen table-9 contract; the baseline data-model omission is superseded. `ck_resilience_experiments_simulation_only` and the no-self-approval checks remain as written. |
| CR-06 | PC-08 and technical spec assume an existing Incident `source_ref` field and an incident service that can join the experiment transaction. In M15, `IncidentService.create` at `backend/app/services/incident_service.py:96` and `_create` at line 144 commit internally, and `Incident` has `fingerprint`/`group_key` but no `source_ref`. Workflow 10 also says incident failure both rolls back and does not roll back completion. | M15 `IncidentService` gets an internal transaction-participating entry point (for example `create(..., commit=False)` / a `create_in_transaction` helper): it flushes and returns the incident without committing, leaving existing callers unchanged. The reliability service opens the transaction, locks the experiment row, calls that entry point, appends one incident timeline event with `append_timeline(..., source_ref="reliability_experiment:<experiment_id>", idempotency_key=<complete key>)`, stores the incident id/number in the experiment `evidence` JSON, completes the experiment and commits once. The incident uses `fingerprint = "reliability_experiment:<experiment_id>"` for traceability; uniqueness is enforced by the experiment row lock and `last_idempotency_key`, not by a new incident column. Any error rolls back the whole transaction, so the experiment stays `running` and no incident, timeline event or audit success row exists. Notifications are sent after commit through the existing `NotificationService` topic `recovery` (the topic is allowed by `backend/app/integrations/platform/notifications.py:24`); a notification failure is logged and never rolls back the completion. Same-key replay returns the same experiment/incident result with no new incident or timeline event; a new key after a terminal state returns `409`. PC-08's `source_ref` wording is replaced by this mechanism. |
| CR-07 | Experiment start is described as `draft → approved → running` in the data model/technical table, as `approved`/`draft → running` in the API spec, and testing strategy says start from draft returns `409`. API `ExperimentComplete` says `create_incident` applies to failed or aborted experiments, but the abort endpoint has no such field and workflow 10 contradicts itself. | Frozen experiment transitions: create with `operate_sufficient_simulation` (default) → `draft`; create with `approve_required` → `awaiting_approval`. `start` on `draft` moves directly to `running` in one request after preconditions and blast-radius checks (no persisted `approved` state; `approved_by` stays null); `start` on `approved` → `running`; `start` on `awaiting_approval` is `409`. `approve` is valid only on `awaiting_approval`, by an approver different from the requester. `draft`, `awaiting_approval` and `approved` may `abort` to `aborted` with a reason; `running` may `abort`, complete `completed`/`failed`, or hit an abort condition. `create_incident` is honoured only on `complete` when `status = failed`; `create_incident=true` with `status=completed` returns `422 validation_error` (`details.reason = "incident_requires_failed_status"`). Abort never accepts `create_incident` and never creates an incident; drills never create experiments' incidents. The testing-strategy sentence saying start from draft is `409` is superseded. |
| CR-08 | DR plan state table has `in_review → draft` "request changes", but none of the 93 endpoints provides that action; `PUT /dr-plans/{id}` only mentioned editing a draft/approved plan. | `PUT /dr-plans/{plan_id}` is allowed in `draft`, `in_review` and `approved`. From `in_review` it requests changes and returns to `draft` (transition recorded in the audit details with `from_status`/`to_status`); from `approved` it moves the working copy to `draft` while the approved snapshot remains immutable. Every successful update requires `expected_version` and increments `version` by one. `retired` is terminal and rejects updates with `409`. |
| CR-09 | Backup policy state has `active ↔ paused`, but create/update bodies expose no `status` field and there is no pause/resume endpoint. | `PUT /reliability/backups/policies/{policy_id}` accepts optional `status` with values `active` or `paused` (omitting it preserves the current value). `retired` is set only by `POST .../retire`; setting it through PUT is rejected with `422 validation_error` (`details.reason = "retired_requires_retire_endpoint"`). Any update on a retired policy is `409`. Every update requires `expected_version` and increments `version`. Retirement requires `reliability:manage` and records a reason; retired is terminal. |
| CR-10 | Backup run state shows `scheduled → running → succeeded/failed`, but there is no start-run endpoint and `complete_backup_run` accepts `scheduled` or `running`. | `complete_backup_run` accepts a `scheduled` or `running` run and sets the final `succeeded` or `failed` status in one request; a direct `scheduled → succeeded/failed` transition is legal and passes through no persisted `running` state. `running` remains valid for externally recorded runs (`record_backup_run`). `cancel_backup_run` allows only `scheduled → cancelled`. `succeeded → expired` is server-only retention; `failed`, `missed`, `cancelled`, `expired` are terminal; a retry is a new row. |
| CR-11 | PC-07 and workflow 6 require an incident for DR activation, but API `RecoveryExecutionCreate` makes `incident_id` optional and recovery executions have no `dr_plan_id` field. | DR activation is defined as a `guided_manual` recovery execution whose recovery plan has a non-null `dr_plan_id`: `incident_id` is then required (`422 validation_error`, `details.reason = "incident_required_for_dr_activation"`) and the linked DR plan must be `approved` (`409 conflict` otherwise). The link is indirect through `recovery_plans.dr_plan_id`; no new column or endpoint. When the recovery plan has no DR plan link, `incident_id` remains optional. `mode=simulated_drill` requires `drill_id`; a missing drill is `422`. No real failover is executed; the execution is guided/recorded only. |
| CR-12 | Recovery execution start says `planned → in_progress` when caller has approve "or the plan has no approval requirement", but no approval-requirement field exists; `create` with `start=true` by the requester would then let an approver self-approve, contradicting `approver != started_by` and the DB no-self-approval check. | Every recovery execution requires approval before `in_progress`. `create` with `start=true` records the caller as `started_by`: without approve permission, or when the caller is the requester, it lands in `awaiting_approval`; the response wording "in_progress when started" applies only when an approver (holding `reliability:approve`) other than `started_by` starts a previously `planned` execution via `POST .../start`. `planned → in_progress` via `/start` requires approve permission and actor != `started_by`, and sets `approved_by`/`approved_at`; `awaiting_approval → in_progress` via `/approve` has the same SoD guard. A requester cannot self-approve even if they hold `reliability:approve`. The "plan has no approval requirement" clause is removed. |
| CR-13 | Data-model step diagram omits how `blocked` is entered; technical text only says `blocked → ready`. | Frozen step transitions: `pending → ready` when all dependencies are completed or skipped; `pending` or `ready → blocked` when a dependency fails while the execution remains active (optional branch); `blocked → ready` only when every blocking dependency becomes completed or skipped (a failed dependency never resolves); `ready → in_progress`; `in_progress → completed` (success) or `failed` (failure); `ready`/`in_progress → skipped` only for optional steps. `pending` is not started for dependents of a failed required step because the execution becomes `failed`. No step retry endpoint exists; a failed step or execution is terminal. Required-step failure sets the execution to `failed`; blocked optional steps do not prevent completion when all required steps are completed or skipped. Material `pending → ready`/`blocked` transitions are written to the row. |
| CR-14 | Finding state diagram omits `acknowledged → risk_accepted` and the direct recurrence/reopen paths shown in the technical table. | The technical spec section 6.3 table is authoritative: `open` acknowledges; `open`/`acknowledged` resolve (note required, sets `resolved_at`/`resolved_by`); `open`/`acknowledged` risk-accept (future expiry and reason required, sets `resolved_at`); `resolved`/`risk_accepted`/`acknowledged` reopen to `open` (clears `resolved_at`); analysis re-detecting a `resolved`/`risk_accepted` finding reopens automatically with audit; expired risk acceptance is reopened by the scheduler; stale findings are never auto-resolved. |
| CR-15 | Design says `reliability:approve` retires DR plans and recovery plans, while the API routes those endpoints to `reliability:manage` and the design's manage row also lists retire; design has an incomplete "create/approve? no" wording. | Permissions are exactly the five in API spec. `retire_dr_plan` and `retire_recovery_plan` require `reliability:manage`, not approve; `reliability:approve` covers only the four approve actions (`approve_dr_plan`, `approve_recovery_plan`, `approve_recovery_execution`, `approve_experiment`) plus the backup-verification SoD override check in the service. `link_finding_incident` requires `reliability:operate`; finding status transitions and profile CRUD require `reliability:manage`; analytics functions require `reliability:analyze`; all GETs require `reliability:read`. The design approve sentence is superseded. |
| CR-16 | Data-model retention lists automated prune rules, but the technical spec/design scheduler list ends at recurring recovery detection and never prunes; data model also mentions deleting plans while no plan delete endpoint exists. | The scheduler implements every automatic rule in the retention table: prune `reliability_analyses` after 180 days except retain the latest per service; prune closed findings after 24 months; prune backup/verification/restore rows per their 24-month rules; prune `reliability_insights` payloads after 12 months; keep the newest score snapshot per service and prune older than 180 days; DR plans, plan versions, drills, recovery plans/steps/executions, resilience experiments/events and security audit evidence follow their "indefinite" retention and are never pruned by M16. There is no plan DELETE endpoint; exposure changes only through retire/update transitions and retention rules. Retention values are configuration constants in `constants.py`, not new environment settings. |
| CR-17 | Testing strategy and older notes contain statements that contradict the frozen contract: error shape `{detail}`, start-from-draft `409`, incident rollback/abort paths, and plan deletion wording. | Section 6 of this document is the single source for statuses, state transitions and incident behavior. Testing strategy expectations are read with the CR-04, CR-06, CR-07 and CR-16 resolutions; no baseline document is edited by P0. |

## 5. Data-model contract status

### 5.1 The 21 frozen tables

All 21 tables from `docs/milestone-16-data-model.md` are retained; no table is
added, removed or renamed. Every table has `organization_id` and is
tenant-scoped. Table numbering is frozen as follows:

| # | Table | Contract note |
|---|---|---|
| 1 | `service_reliability_profiles` | One per service per org (`uq_..._org_service`); objectives required; `slo_id` FK `ON DELETE SET NULL` (PC-03); delete cascades versions only (CR-01) |
| 2 | `service_reliability_profile_versions` | Immutable history; cascade on profile delete |
| 3 | `reliability_analyses` | Run lifecycle `queued → running → completed` or `failed`; failed runs store no partial findings |
| 4 | `reliability_findings` | Fingerprint-deduplicated; `resolved_at`/`resolved_by` (PC-02); transitions in CR-14 |
| 5 | `resilience_score_snapshots` | Seven component scores; latest-per-service projection; batch idempotency (CR-03) |
| 6 | `dr_plans` | Working row with `version`; immutable versions in table 8; state transitions CR-08 and CR-11 |
| 7 | `dr_plan_services` | Covered-service links; all resolved in the same org |
| 8 | `dr_plan_versions` | Immutable approved snapshots; approve requires approver != author/submitter |
| 9 | `recovery_drills` | `ck_recovery_drills_simulation_only (simulated IS TRUE)` (PC-04/CR-05); states in section 5.4 |
| 10 | `backup_policies` | Unique name per org; `active ↔ paused` through PUT status (CR-09); retire terminal |
| 11 | `backup_runs` | Run lifecycle and direct scheduled completion (CR-10); retry is a new row |
| 12 | `backup_verifications` | Append-only verdict history; newest projects to run state; checksum mismatch forces failed |
| 13 | `restore_validations` | Isolated target required; queued/running completion; no real restore executed |
| 14 | `recovery_plans` | Approved immutable snapshot via `version`; editing approved returns to draft; only approved plans create executions |
| 15 | `recovery_steps` | Plan-step DAG; editable only while plan is `draft`; cycle/missing dependency rejected with `400 bad_request` |
| 16 | `recovery_executions` | `plan_snapshot` frozen; no-self-approval check; transitions in section 5.4 and CR-12 |
| 17 | `recovery_step_executions` | Material dependency/blocked states (CR-13); no retry endpoint |
| 18 | `service_resilience_controls` | Natural key `(organization_id, service_id, control_type, target_ref)`; assessment recomputed; no command action |
| 19 | `resilience_experiments` | `ck_resilience_experiments_simulation_only (simulated IS TRUE)` and no-self-approval check; states in CR-07 |
| 20 | `resilience_experiment_events` | Append-only ordered events (`seq` per experiment), including incident link events |
| 21 | `reliability_insights` | Advisory only; `queued → completed` (or deterministic fallback with `degraded_reason`) or `failed`; terminal final |

Enums and column sets remain exactly as `docs/milestone-16-data-model.md`
defines them except for the P0 column additions in section 5.3. Foreign keys
target only these tables or existing M10–M15 tables (`services`, `slos`,
`incidents`, `twin_resources`, `communication_templates`,
`remediation_actions`); cross-tenant ids are never resolved. Existing tables
M1–M15 are not altered by the M16 migration; the M16 migration follows
`fa34b07874e6` (M15 head).

### 5.2 Required constraints confirmed by P0

- `ck_recovery_drills_simulation_only (simulated IS TRUE)` is part of table 9
  (CR-05); `ck_resilience_experiments_simulation_only` and
  `ck_resilience_experiments_no_self_approval` remain.
- `ck_recovery_executions_no_self_approval` remains and is also enforced by
  service guards on start and approve (CR-12).
- Profile RTO `>= 1`, RPO `>= 0` (CR-02); DR-plan and recovery-plan RTO/RPO
  validation as documented in the data model; backup policy `rpo_minutes > 0`,
  retention `>= 1`.
- `recovery_step_executions` and `dr_plan_services` enforce parent/organisation
  coherence; step order/DAG validation returns `400 bad_request`.
- No check permits `simulated = false`, a real command `is_automated = true`
  or an applied recommendation without evidence (section 5.3 columns do not
  change these constraints).

### 5.3 P0 idempotency column amendment (columns only, still 21 tables)

Frozen CR-03 storage. All added columns are nullable, have no default, are not
exposed in read schemas, and are added only to new M16 tables:

| Tables | Added columns | Unique index |
|---|---|---|
| Existing create-key tables: 3 `reliability_analyses`, 11 `backup_runs`, 12 `backup_verifications`, 13 `restore_validations`, 16 `recovery_executions`, 19 `resilience_experiments`, 21 `reliability_insights` | `idempotency_fingerprint String(64)` | Existing `idempotency_key` unique index unchanged |
| Create endpoints without a key column: 1 `service_reliability_profiles`, 4 `reliability_findings`, 5 `resilience_score_snapshots`, 6 `dr_plans`, 9 `recovery_drills`, 10 `backup_policies`, 14 `recovery_plans` | `idempotency_key String(160)`, `idempotency_fingerprint String(64)` | Partial unique `(organization_id, idempotency_key)` per table except snapshots: `(organization_id, service_id, idempotency_key)` |
| Action/transition parent tables: 4 `reliability_findings`, 6 `dr_plans`, 9 `recovery_drills`, 10 `backup_policies`, 11 `backup_runs`, 13 `restore_validations`, 14 `recovery_plans`, 16 `recovery_executions`, 17 `recovery_step_executions`, 18 `service_resilience_controls`, 19 `resilience_experiments` | `last_idempotency_key String(160)`, `last_idempotency_fingerprint String(64)` | Partial unique `(organization_id, last_idempotency_key)` per table |

`resilience_score_snapshots` rows in one `compute_scores` batch share the key
and fingerprint; the batch is serialized with a PostgreSQL advisory
transaction lock on the scoped key and the unique index prevents a second
row for the same service. Tables 2, 7, 8, 15 and 20 are immutable/history or
plan-child tables and need no idempotency columns. Tables with existing
`idempotency_key` keep their partial unique index; replay behaviour is
defined in CR-03 and section 6.3.

### 5.4 State machines (authoritative transitions)

| Entity | Legal transitions and guards |
|---|---|
| Profile | No status column. Create inserts version 1; PUT requires `expected_version`, increments `version`, inserts a version row; DELETE `204` cascades versions only (CR-01). |
| Analysis | `queued → running → completed` or `failed`; failure stores `error_message` and no partial findings; terminal states never change; a new run is a new row. |
| Finding | `open → acknowledged`; `open`/`acknowledged → resolved` (note required, sets `resolved_at`); `open`/`acknowledged → risk_accepted` (future expiry + reason, sets `resolved_at`); `resolved`/`risk_accepted`/`acknowledged → open` via reopen (reason, clears `resolved_at`); analysis recurrence reopens; scheduler reopens expired risk acceptance; no auto-resolve; same-state request is `409` unless an idempotent replay (CR-14). |
| DR plan | `draft → in_review` (submit); `in_review → draft` (PUT update / request changes, CR-08); `draft`/`in_review` → `approved` (approve; approver != author/submitter; immutable version row); `approved → draft` (PUT update, snapshot retained); `draft`/`in_review`/`approved → retired` (reason; terminal); update increments `version` with `expected_version`; retired rejects all updates. |
| Recovery drill | `scheduled → in_progress → passed`/`failed`/`inconclusive`; `scheduled` and `in_progress → cancelled` (reason); terminal states final; failover simulation calls `run_fault_simulation` only when `simulated IS TRUE`; completion records achieved RTO/RPO where measured and objective flag `null` when unknown. |
| Backup policy | `active ↔ paused` via PUT status (CR-09); active/paused → retired (terminal; manage; reason); no DELETE; every PUT requires `expected_version`. |
| Backup run | Recorded as `scheduled`/`running`/terminal (`succeeded`/`failed`); `complete` accepts `scheduled`/`running → succeeded`/`failed` directly (CR-10); `scheduled → cancelled`; `scheduled → missed` when grace elapses; `succeeded → expired` via retention; failed/missed/cancelled/expired terminal; retry is a new row. |
| Backup verification | Append-only `passed`/`failed`/`inconclusive`; checksum mismatch downgrades to failed; recorder != verifier unless caller holds `reliability:approve` and supplies a reason; newest verification projects to run state; history never deleted. |
| Restore validation | `queued → running → passed`/`failed`/`inconclusive`; `queued`/`running → aborted`; no real restore executed; completion stores derived achieved RTO/RPO and provenance; objective flag null when unknown. |
| Recovery plan | `draft → approved → retired`; approve requires `reliability:approve`, approver != `author_id`, valid DAG; editing approved returns to draft while in-flight executions use `plan_snapshot`; only approved plans create executions; steps editable only in draft; retired terminal. |
| Recovery execution | create (approved plan) → `planned`, or after start → `awaiting_approval`; `planned` + start with approve and actor != `started_by` → `in_progress` (sets approved fields); `planned` without approve/self → `awaiting_approval`; `awaiting_approval` + approve by approver != `started_by` → `in_progress`; `planned`/`awaiting_approval → aborted`; `in_progress ↔ paused` (resume only when no failed required step); `in_progress → completed` when every required step is completed or skipped; `in_progress → failed` on required-step or explicit failure (`failure_declared_at` set); `in_progress`/`paused → aborted`; terminal final (CR-12). `create` with `start=true` by the requester is never `in_progress`. |
| Recovery step execution | `pending → ready` when dependencies completed/skipped; `pending`/`ready → blocked` when an optional-branch dependency fails; `blocked → ready` only when all blocking dependencies become completed/skipped; `ready → in_progress`; `in_progress → completed`/`failed`; `ready`/`in_progress → skipped` only when `is_optional`; no retry (CR-13). |
| Resilience experiment | Create → `draft` (default policy) or `awaiting_approval` (`approve_required`); `draft → running` directly on start (checks pass; no persisted approved intermediate) or `approved → running`; `awaiting_approval → approved` by approver != requester; `awaiting_approval` start is `409`; `draft`/`awaiting_approval`/`approved` abort → `aborted`; `running` tick → `running`; `running` complete → `completed` or `failed`; `running` abort/abort-condition → `aborted`; terminal final; only `complete` with `status=failed` may create an incident (CR-07). |
| Control and insight | Controls have no workflow status; `assessment_status` is recomputed (`unknown`/`compliant`/`gap`/`not_applicable`); `recommendation_applied` is a separate attestation requiring `applied_evidence` and `applied_by`; upsert is natural-key idempotent. Insights `queued → completed` (or fallback with `degraded_reason`) or `failed`; terminal final; a new request creates a new row. |

### 5.5 Retention and deletion

CR-16 applies the data-model retention table as the complete automated rule
set; no API deletes plans, findings, drills or audit evidence. The newest
score snapshot per service is retained. Scheduled prunes run inside the M16
scheduler with per-item exception isolation. Retention constants live in
`backend/app/reliability/constants.py`; no new environment settings.

## 6. API contract status

### 6.1 Complete 93-endpoint inventory

Base path: `/api/v1/reliability`. The 93 functions are unique, appear in
`docs/milestone-16-phase2-dependency-matrix.md` section 5 and are grouped as:

| Group | Count | Endpoint functions |
|---|---|---|
| Overview and reports | 2 | `reliability_overview`, `posture_report` |
| Service reliability profiles | 7 | `list_profiles`, `create_profile`, `get_profile`, `update_profile`, `delete_profile`, `list_profile_versions`, `get_service_reliability` |
| Reliability analyses and dependency/failure analysis | 7 | `run_analysis`, `list_analyses`, `get_analysis`, `dependency_graph`, `dependency_failure_analysis`, `dependency_cascade`, `dependency_blast_radius` |
| Findings | 8 | `list_findings`, `create_finding`, `get_finding`, `acknowledge_finding`, `resolve_finding`, `risk_accept_finding`, `reopen_finding`, `link_finding_incident` |
| Resilience scores | 4 | `compute_scores`, `list_scores`, `latest_score`, `score_history` |
| DR plans | 9 | `list_dr_plans`, `create_dr_plan`, `get_dr_plan`, `update_dr_plan`, `submit_dr_plan`, `approve_dr_plan`, `retire_dr_plan`, `list_dr_plan_versions`, `dr_plan_readiness` |
| Recovery drills | 6 | `list_drills`, `create_drill`, `get_drill`, `start_drill`, `complete_drill`, `cancel_drill` |
| Backup policies, runs, verifications and restores | 17 | `list_backup_policies`, `create_backup_policy`, `get_backup_policy`, `update_backup_policy`, `retire_backup_policy`, `list_backup_runs`, `record_backup_run`, `get_backup_run`, `complete_backup_run`, `cancel_backup_run`, `record_backup_verification`, `list_backup_verifications`, `backup_compliance`, `list_restore_validations`, `create_restore_validation`, `get_restore_validation`, `complete_restore_validation` |
| Recovery plans | 6 | `list_recovery_plans`, `create_recovery_plan`, `get_recovery_plan`, `update_recovery_plan`, `approve_recovery_plan`, `retire_recovery_plan` |
| Recovery executions | 11 | `list_recovery_executions`, `create_recovery_execution`, `get_recovery_execution`, `approve_recovery_execution`, `start_recovery_execution`, `start_recovery_step`, `complete_recovery_step`, `pause_recovery_execution`, `resume_recovery_execution`, `complete_recovery_execution`, `abort_recovery_execution` |
| Service resilience controls | 2 | `list_service_controls`, `upsert_service_control` |
| Resilience experiments (simulation only) | 8 | `list_experiments`, `create_experiment`, `get_experiment`, `approve_experiment`, `start_experiment`, `abort_experiment`, `complete_experiment`, `list_experiment_events` |
| RTO/RPO objectives | 2 | `list_objectives`, `objective_trend` |
| Resilience insights (advisory) | 3 | `list_insights`, `generate_insight`, `get_insight` |
| Recovery evidence | 1 | `list_evidence` |

Method distribution: 44 GET, 44 POST, 4 PUT, 1 DELETE. Permission
distribution: 44 `read`, 3 `analyze`, 23 `operate`, 19 `manage`, 4 `approve`.
Idempotency distribution: all 44 POST endpoints are `Idem yes`; the 4 PUT and
1 DELETE endpoints are `Idem no`. No route is added, removed or renamed by P0.

### 6.2 Validation, pagination, filters and errors

- **Authentication/tenant:** bearer token and existing role middleware;
  every query scopes by `organization_id`; cross-tenant object ids return
  `404 not_found` without revealing existence. `organization_id` is never
  read from a request body.
- **Validation:** Pydantic schemas reject unknown/out-of-range fields with
  `422 validation_error`; domain checks use `422` with a stable
  `details.reason`/`details.code`. Structural configuration failures
  (cron syntax, unknown timezone, invalid step DAG/cycle/missing dependency,
  malformed time range) return `400 bad_request`. `manual_only_v1` is returned
  with `422` when `is_automated: true`; `simulation_only_v1` when an
  experiment/drill attempts `simulated: false`. No real action is attempted
  on either path.
- **Pagination:** every list endpoint uses `limit` (default 50, minimum 1,
  maximum 200) and `offset` (default 0, minimum 0) and returns
  `{items, total, limit, offset}`; invalid limits/offsets are `422`.
  Time filters are ISO-8601 UTC with `from`/`to` inclusive; malformed ranges
  are `400 bad_request`. Evidence lists cap embedded evidence at 64 KB and
  return at most 200 items per page (PC-09).
- **Error shape:** `{"error": {"code": "...", "message": "...", "details": {...}}}`
  from `AppError` (`backend/app/core/exceptions.py`). Status table is frozen
  in CR-04: `201` create, `200` read/PUT/actions, `204` profile DELETE, `400`,
  `401 unauthorized`, `403 forbidden` (including SoD with
  `details.reason = "self_approval_not_allowed"`), `404 not_found`, `409
  conflict` (duplicate name/profile, `expected_version` mismatch, invalid
  transition with `current_status`/`action`, `idempotency_conflict`), `422
  validation_error`, `500 internal_error` with no stack trace. `409` details
  names the current status and attempted action.
- **Protected fields:** server-controlled fields (`id`, `organization_id`,
  timestamps, computed scores, `approved_by`, `approved_at`, `resolved_at`,
  `version`, `evidence` projections) are rejected or ignored from input as
  the schemas define; client cannot set them.

### 6.3 Idempotency contract

- Key source: `Idempotency-Key` header preferred, or `idempotency_key` in the
  JSON body as the M15-compatible fallback; 1–160 characters after trimming;
  missing key on an `Idem yes` endpoint returns `422 validation_error`
  (`details.reason = "idempotency_key_required"`). Put keys only on POST.
- Scope and fingerprint: `(organization_id, endpoint_function, key)` with the
  SHA-256 canonical request fingerprint defined in CR-03. Fingerprints include
  the endpoint function and the validated body excluding
  `idempotency_key`; header/body key forms are normalized to the same key.
- Replay: matching key + fingerprint returns the existing result with
  `Idempotent-Replayed: true`, same resource ids and no new row, side effect
  or notification; the response reflects the current committed row state.
  Different fingerprint under the same key is `409 conflict` with
  `details.code = "idempotency_conflict"`. A failed or denied transaction is
  not cached; a retry after fixing input may proceed.
- State guard: a different key against a terminal or wrong-state row is
  `409` per the state tables (except explicit idempotent replay); repeated
  transition is never silently successful with a fresh key.
- Batch `compute_scores`: one key for the request; snapshots share it; replay
  returns the same snapshot set; additional service ids under the same key
  with a different body are `idempotency_conflict`.
- Natural-key creation: `create_finding` with the same fingerprint returns the
  existing finding without a second row or overwriting its last transition
  key; a new key with identical content is treated as the same natural-key
  result (200, `Idempotent-Replayed: true`), not a duplicate.
- PUT/DELETE: no idempotency key; PUT is guarded by `expected_version` and
  natural resource identity; DELETE profile is a single `204` and is not
  repeat-protected after deletion.
- Hook: every successful mutation writes its security-audit row in the same
  transaction and stores the idempotency key/fingerprint only in the columns
  in section 5.3 (never in the audit chain as a lookup mechanism).

### 6.4 Route policy and audit

- Every route has exactly one required permission and a `ROUTE_POLICY` entry
  keyed `reliability.<function>` (93/93); unknown routes are denied by default.
- Every successful mutation writes a `SecurityAuditEvent` in the same
  transaction via the existing security audit service; denied permission
  checks are recorded with outcome `denied` without committing domain rows.
  Audit details include endpoint function, resource id/type, state
  `from_status`/`to_status`, `expected_version`, idempotency key presence (not
  secret material), and reason codes. Incident-linked actions also append
  incident timeline events with `source_ref =
  "reliability_<resource>:<resource_id>"` and no duplicate event on replay.
- Lists and details never return secrets, credentials, raw connector payloads
  or another tenant's identifiers.

## 7. Workflow and security status

### 7.1 Twelve workflows (contract freeze)

| # | Workflow | Trigger and state contract | P0 notes |
|---|---|---|---|
| 1 | Service reliability assessment | Profile/analysis request; `reliability_profile_service` + `reliability_analysis_service`; analysis `queued → running → completed/failed`; findings upserted by fingerprint; posture report reads persisted state | CR-02/CR-14 apply; no partial findings on failed analysis |
| 2 | Dependency failure and blast-radius analysis | Read-only twin graph reads (`GET analysis/graph/failure-analysis/cascade/blast-radius`); SPOF, shared dependency, failure-domain, cycles, blast/cascade; `graph_too_large` before deep analysis | AD-09; no M16 mutation of twin graph |
| 3 | Backup creation, result ingestion and verification | Policy create/update/retire; scheduler materializes `scheduled` runs; external run recorded idempotently; verification appended with SoD override; checksum mismatch forces failed; findings for failed/missed runs | CR-09/CR-10, CR-16; no connector is called by M16 |
| 4 | Backup restore drill | Restore validation create → complete with isolated target; evidence and findings; no real restore | `restore_validations` transitions; no execution gateway |
| 5 | Recovery drill (simulated/tabletop/restore verification) | Drill create → start → complete/cancel; `failover_simulation` uses `FAULT_KINDS`/`run_fault_simulation`; `simulated` DB check PC-04; achieved RTO/RPO and objective flag stored | CR-05; no real fault injection |
| 6 | DR plan and activation | DR plan draft→in_review→approved→retired; recovery plan draft→approved→retired; activation creates guided recovery execution with incident required when linked to DR plan | CR-07/08/11/12; no failover action |
| 7 | Recovery orchestration and verification | Execution create/start/approve, step start/complete, pause/resume/complete/abort; material step status; required-step failure fails execution; terminal actions `409` | CR-12/CR-13; no command execution |
| 8 | RTO/RPO compliance and reporting | Reads objectives/trends from profiles, drills, restore validations and recovery executions; unknown objective flag null when measurement absent; no fabricated target | AD-04; read-only endpoints |
| 9 | Controlled resilience test | Experiment create (draft or awaiting_approval) → approve/start → tick/abort/complete; frozen scope/blast limit; preconditions rechecked at start; every event appended; drills use their own states | CR-07; only simulated, `simulated=false` → `422 simulation_only_v1` |
| 10 | Resilience test failure and incident creation | Only `complete_experiment` with `status=failed` and `create_incident=true`; one transaction creates incident via M15 service, appends timeline, writes evidence id; notification after commit; rollback on failure; no incident on abort/completed/drills | CR-06/CR-07; strongest P0 amendment (PC-08) |
| 11 | Post-recovery and postmortem learning | Incident timeline/evidence reads, manual finding creation and finding→incident link (`operate`), insights/recommendations; evidence refs validated server-side; no automatic findings from AI | PC-09; no cross-tenant incident link; insight is advisory |
| 12 | Reliability posture improvement tracking | Finding transitions/reopen/expiry; score snapshots; posture trend/report; expired acceptance reopened by scheduler; analysis failure preserves prior snapshots; stale findings never auto-resolved | CR-14/CR-16; no invented resolved state |

### 7.2 Permissions, roles and separation of duties

The five permissions and the existing-role mapping are frozen (CR-15):

| Permission | Scope | Roles that hold it |
|---|---|---|
| `reliability:read` | All GET endpoints and read-only analyses | `viewer`, `security_auditor`, `operations_engineer`, `incident_responder`, `sre_lead`, `org_admin`, `platform_admin` |
| `reliability:analyze` | `run_analysis`, `compute_scores`, `generate_insight` | `operations_engineer`, `sre_lead`, `org_admin`, `platform_admin` |
| `reliability:operate` | Backup runs/verifications/restore validations; drills create/start/complete/cancel; recovery executions create/start/step/pause/resume/complete/abort; experiments create/start/abort/complete; finding-to-incident link | `operations_engineer`, `incident_responder`, `sre_lead`, `org_admin`, `platform_admin` |
| `reliability:manage` | Profile CRUD; manual finding and finding transitions; DR plan create/update/submit/retire; backup policy create/update/retire; recovery plan create/update/retire; control upsert | `operations_engineer`, `sre_lead`, `org_admin`, `platform_admin` |
| `reliability:approve` | `approve_dr_plan`, `approve_recovery_plan`, `approve_recovery_execution`, `approve_experiment`, backup-verification SoD override | `sre_lead`, `org_admin`, `platform_admin` |

`reliability:approve` is never implied by `reliability:operate`; approve
endpoints are never granted to `operations_engineer` or `incident_responder`.
Retiring DR/recovery plans requires `reliability:manage`, not
`reliability:approve` (CR-15). A missing permission is `403 forbidden`.

SoD rules: approver != author/submitter/requester for DR plans, recovery
plans, recovery executions and `approve_required` experiments; verification
recorder != verifier unless caller holds `reliability:approve` and a reason
is recorded; start of a recovery execution requires an approver different
from `started_by` (CR-12); self-approval is `403 forbidden` with
`details.reason = "self_approval_not_allowed"` and leaves state unchanged.

### 7.3 Safety, AI, notifications and scheduler

- Safety boundary: M16 never calls a failover controller, failover API,
  restore operation, backup agent mutation, traffic switch, runtime
  configuration write or chaos injector. Experiments/drills require
  `simulated IS TRUE`; controls have `is_automated` false enforced
  (`manual_only_v1`); insights are advisory and never apply a recommendation.
- AI insights use `ai_investigator` (`resolve_llm_config`,
  `create_llm_client`, prompt guard, timeout and deterministic fallback);
  model output is stored as advisory with evidence references checked
  against persisted rows; provider failure never blocks mutations.
- Notifications use the existing platform `NotificationService` and allowed
  topic `recovery`; delivery is asynchronous/after-commit and failures are
  logged without rolling back.
- Scheduler uses the lifespan loop pattern of `sre_scheduler`/
  `command_scheduler` with its own `<name>_scheduler_enabled` setting,
  per-item exception isolation, graceful shutdown, and the retention/prune
  steps in CR-16; no external worker/queue dependency.
- Evidence/report endpoints project only server-persisted evidence and
  timeline links; raw provider payloads, credentials and cross-tenant ids
  are never returned.

### 7.4 Ten frozen frontend pages

| # | Page | Route |
|---|---|---|
| 1 | Reliability Overview | `/reliability` |
| 2 | Service Resilience Detail | `/reliability/services/:serviceId` |
| 3 | Dependency and Blast-Radius Explorer | `/reliability/dependencies` |
| 4 | Backup Inventory | `/reliability/backups` |
| 5 | Backup Verification | `/reliability/backups/verification` |
| 6 | Recovery Operations | `/reliability/recovery` |
| 7 | Disaster Recovery Plans | `/reliability/dr-plans` |
| 8 | RTO/RPO Dashboard | `/reliability/objectives` |
| 9 | Resilience Testing Lab | `/reliability/testing` |
| 10 | Recovery Evidence and Reports | `/reliability/evidence` |

Pages call only the 93 endpoints, show permission-denied and empty states,
and never present simulated drills or advisory insights as real actions or
compliance facts. Frontend implementation remains P8/P9; no M16 page exists
at P0.

## 8. Unresolved issues, implementation prerequisites and files

### 8.1 Unresolved contract questions

**None.** Every AD and PC is decided, every found contradiction is resolved
in the CR register, and the counts remain unchanged. The following are
implementation prerequisites recorded so Phase 3 does not silently omit
them; they are not open design questions:

1. **M15 internal incident helper (CR-06):** P5/P6 must add a
   transaction-participating entry point to `IncidentService` (default
   behaviour unchanged) and a regression test that an incident failure rolls
   back experiment completion. No M15 table, endpoint or response changes.
2. **P1 migration additions (CR-03/CR-05):** the M16 migration must include
   the nullable idempotency columns/indexes in section 5.3 and
   `ck_recovery_drills_simulation_only`. Table count remains 21; no existing
   M1–M15 table is altered.
3. **Tier-default values (AD-04/CR-02):** no product-supplied tier default
   table exists on this host; M16 never invents one. If product later
   supplies tier defaults, that is a new contract change, not a P0 default.
4. **Runtime baseline (AD-01/AD-05):** Docker/M9 deployment and production
   metric baselines are unavailable on this host; performance thresholds
   remain to be measured in P8 rather than claimed as satisfied at P0.

### 8.2 Files created or modified by P0

- Created: `docs/milestone-16-p0-contract-freeze.md` (this document).
- Updated: `docs/ENGINEERING_STATUS.md` (P0 completion status and document
  link; no code or tests changed).

No application code, migration, route, permission seed, test, dependency or
frontend file was created or modified. The Phase 1 and Phase 2 documents are
preserved unchanged.
