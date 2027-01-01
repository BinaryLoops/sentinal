# Milestone 16 — Data model

Status: **design complete; P1 data layer implemented.** The tables and enums below exist
as SQLAlchemy models in `backend/app/models/reliability.py` and
`backend/app/models/enums.py`, with migration
`backend/alembic/versions/a7d3e91c5b42_milestone_16_reliability_foundation.py`
(`down_revision = "9d1e4c7a2b10"`). M16 services, API routes and frontend pages are not
implemented yet.

This document is the normative M16 database design. It is paired with
[milestone-16-design.md](milestone-16-design.md) (module behaviour) and
[milestone-16-api-spec.md](milestone-16-api-spec.md) (REST contract).

## Conventions inherited from the repository

- SQLAlchemy 2 typed models, one file `backend/app/models/reliability.py`
  (registered in `backend/app/models/__init__.py`).
- Every table inherits `UUIDPrimaryKeyMixin`, `TenantScopedMixin`
  (`organization_id`, FK `organizations.id` `ON DELETE CASCADE`, indexed) and
  `TimestampMixin` (`created_at`, `updated_at`), from `backend/app/db/base.py`
  and `backend/app/core/tenancy.py`. Join/detail tables that carry no
  organisation of their own still store `organization_id` so tenant filters and
  composite indexes stay uniform (same approach as M15 tables).
- Enums are Python `str, Enum` classes in `backend/app/models/enums.py`, mapped
  with `str_enum(EnumCls)` (`non-native`, `VARCHAR(32)` + constraint) exactly as
  M15 does. No PostgreSQL `ENUM` type is created and no `ALTER TYPE` is needed.
- Money-like numeric values are not used. Durations are whole minutes
  (`Integer`), sizes are `BigInteger` bytes, probabilities and scores are
  `Float` rounded at the boundary.
- All timestamps are `DateTime(timezone=True)` (UTC).
- Naming follows `NAMING_CONVENTION` in `db/base.py`: `uq_<table>_<cols>`,
  `fk_<table>_<col>_<referred>`, `ix_...`. Partial unique indexes are named
  explicitly.
- JSONB payloads have bounded size at the API boundary (evidence <= 64 KB).

## Entity map

```mermaid
erDiagram
    organizations ||--o{ services : ""
    services ||--o| service_reliability_profiles : "has"
    service_reliability_profiles ||--o{ service_reliability_profile_versions : "snapshots"
    services ||--o{ reliability_findings : "about"
    reliability_analyses ||--o{ reliability_findings : "produces"
    services ||--o{ resilience_score_snapshots : "scored"

    dr_plans ||--o{ dr_plan_services : "covers"
    services ||--o{ dr_plan_services : ""
    dr_plans ||--o{ dr_plan_versions : "approved snapshots"
    dr_plans ||--o{ recovery_drills : "drilled by"

    backup_policies ||--o{ backup_runs : "schedules"
    backup_runs ||--o{ backup_verifications : "verified by"
    backup_runs ||--o{ restore_validations : "restored in"
    recovery_drills ||--o{ restore_validations : "may reference"

    dr_plans ||--o{ recovery_plans : "operationalised by"
    recovery_plans ||--o{ recovery_steps : "ordered steps"
    recovery_plans ||--o{ recovery_executions : "executed as"
    recovery_executions ||--o{ recovery_step_executions : "tracks"
    incidents ||--o{ recovery_executions : "optional link"
    recovery_drills ||--o{ recovery_executions : "drill link"
    recovery_steps ||--o{ recovery_step_executions : ""

    services ||--o{ service_resilience_controls : "safeguards"
    services ||--o{ resilience_experiments : "targeted by"
    dr_plans ||--o{ resilience_experiments : "optional link"
    recovery_drills ||--o{ resilience_experiments : "optional link"
    resilience_experiments ||--o{ resilience_experiment_events : "append-only log"
    services ||--o{ reliability_insights : "scoped to"
```

## Enum catalogue (`backend/app/models/enums.py`)

| Enum | Values |
|---|---|
| `RecoveryPattern` | `backup_restore`, `pilot_light`, `warm_standby`, `hot_standby`, `active_active` |
| `ReliabilityFindingCategory` | `availability`, `dependency`, `backup`, `recovery`, `dr`, `observability`, `runtime_resilience` |
| `ReliabilityFindingType` | `single_point_of_failure`, `unreplicated_data_store`, `shared_dependency`, `failure_domain_concentration`, `dependency_cycle`, `evidence_gap`, `unmonitored_service`, `backup_coverage_gap`, `backup_failed`, `backup_missed`, `backup_verification_failed`, `verification_overdue`, `rpo_exceeded`, `dr_plan_missing`, `dr_plan_review_overdue`, `dr_plan_rto_rpo_mismatch`, `drill_overdue`, `drill_failed`, `drill_objective_missed`, `restore_validation_missing`, `restore_validation_failed`, `recovery_step_failed`, `rpo_exceeds_rto`, `resilience_control_gap`, `resilience_control_unknown`, `resilience_experiment_failed`, `resilience_experiment_aborted`, `rto_rpo_unmeasured`, `rto_rpo_objective_missed`, `recurring_recovery_failure` |
| `ReliabilityFindingSeverity` | `critical`, `high`, `medium`, `low`, `info` |
| `ReliabilityFindingStatus` | `open`, `acknowledged`, `resolved`, `risk_accepted` |
| `ReliabilityFindingTargetType` | `service`, `resource`, `dependency`, `failure_domain`, `backup_policy`, `backup_run`, `dr_plan`, `recovery_plan`, `recovery_execution`, `resilience_experiment`, `organization` |
| `ReliabilityFindingSourceType` | `analysis`, `backup`, `drill`, `recovery`, `scheduler`, `manual`, `experiment`, `control`, `objective` |
| `ReliabilityAnalysisType` | `dependency_graph`, `spof`, `blast_radius`, `cascade`, `failure_domain`, `posture`, `score` |
| `ReliabilityAnalysisStatus` | `queued`, `running`, `completed`, `failed` |
| `ResilienceGrade` | `a`, `b`, `c`, `d`, `f` |
| `ResilienceConfidence` | `normal`, `low` |
| `DRPlanStatus` | `draft`, `in_review`, `approved`, `retired` |
| `DrillType` | `tabletop`, `failover_simulation`, `restore_verification`, `backup_verification` |
| `DrillStatus` | `scheduled`, `in_progress`, `passed`, `failed`, `inconclusive`, `cancelled` |
| `BackupTargetType` | `database`, `storage`, `vm`, `config`, `secret_store`, `service_state`, `other` |
| `BackupType` | `full`, `incremental`, `differential` |
| `BackupPolicyStatus` | `active`, `paused`, `retired` |
| `BackupRunStatus` | `scheduled`, `running`, `succeeded`, `failed`, `missed`, `expired`, `cancelled` |
| `BackupRunTrigger` | `schedule`, `manual`, `connector_sync` |
| `BackupVerificationState` | `not_required`, `pending`, `passed`, `failed`, `inconclusive` |
| `BackupVerificationType` | `checksum`, `encryption_attestation`, `metadata_check`, `restore_sample` |
| `BackupVerificationMethod` | `manual_attestation`, `connector_check`, `restore_test` |
| `BackupVerificationVerdict` | `passed`, `failed`, `inconclusive` |
| `RestoreValidationStatus` | `queued`, `running`, `passed`, `failed`, `inconclusive`, `aborted` |
| `RecoveryPlanStatus` | `draft`, `approved`, `retired` |
| `RecoveryStepType` | `manual_action`, `verification`, `communication`, `approval_gate`, `wait_condition`, `remediation_reference`, `evidence_capture` |
| `RecoveryExecutionMode` | `guided_manual`, `simulated_drill` |
| `RecoveryExecutionStatus` | `planned`, `awaiting_approval`, `in_progress`, `paused`, `completed`, `failed`, `aborted` |
| `RecoveryStepStatus` | `pending`, `blocked`, `ready`, `in_progress`, `completed`, `skipped`, `failed` |
| `RecoveryStepOutcome` | `success`, `failure`, `skipped` |
| `ResilienceControlType` | `timeout`, `retry_policy`, `exponential_backoff_jitter`, `circuit_breaker`, `bulkhead`, `rate_limit`, `load_shedding`, `graceful_degradation`, `failover_coordination` |
| `ResilienceControlStatus` | `unknown`, `gap`, `compliant`, `not_applicable` |
| `ControlObservationSource` | `manual_attestation`, `connector_evidence`, `telemetry_evidence`, `unknown` |
| `ResilienceExperimentType` | `dependency_outage`, `service_unavailability`, `latency_injection`, `network_partition`, `database_failover_simulation` |
| `ExperimentApprovalPolicy` | `operate_sufficient_simulation`, `approve_required` |
| `ExperimentStatus` | `draft`, `awaiting_approval`, `approved`, `running`, `completed`, `failed`, `aborted` |
| `InsightType` | `explain_propagation`, `identify_weak_dependencies`, `predict_reliability_risk`, `recommend_recovery_plan`, `recommend_runtime_controls`, `summarize_test_results`, `recurring_recovery_failures`, `summarize_posture` |
| `InsightStatus` | `queued`, `completed`, `failed` |

## Tables

### 1. `service_reliability_profiles`

Current reliability objectives for a service. One row per service per
organisation.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | UUID | no | uuid4 | PK |
| `organization_id` | UUID FK `organizations.id` CASCADE | no | | tenant |
| `service_id` | UUID FK `services.id` CASCADE | no | | unique per org |
| `criticality` | `ServiceTier` (existing enum: critical/high/standard) | no | copied from service | business criticality override |
| `recovery_pattern` | `RecoveryPattern` | no | `backup_restore` | |
| `rto_minutes` | Integer | no | | check `>= 1` |
| `rpo_minutes` | Integer | no | | check `>= 0` |
| `business_function` | String(160) | no | `""` | business function the service supports |
| `business_impact_description` | Text | no | `""` | plain-language description of impact on outage; max 2,000 chars |
| `is_tier_default` | Boolean | no | `false` | true while RTO/RPO are unconfirmed suggestions |
| `slo_id` | UUID FK `slos.id` SET NULL | yes | | optional availability objective; must belong to the same service |
| `owner` | String(120) | no | `""` | free-text accountable owner |
| `notes` | Text | no | `""` | max 4,000 chars validated at schema |
| `version` | Integer | no | 1 | increments on each accepted update |
| `created_by` | UUID FK `users.id` SET NULL | yes | | |
| `updated_by` | UUID FK `users.id` SET NULL | yes | | |
| `created_at`, `updated_at` | timestamptz | no | now() | mixin |

Constraints and indexes:

- `uq_service_reliability_profiles_org_service (organization_id, service_id)`
- `ck_service_reliability_profiles_rto_positive (rto_minutes >= 1)`
- `ck_service_reliability_profiles_rpo_non_negative (rpo_minutes >= 0)`
- index `ix_service_reliability_profiles_org_criticality (organization_id, criticality)`

### 2. `service_reliability_profile_versions`

Immutable snapshot on every profile change (same idea as `slo_versions`).

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `profile_id` | UUID FK `service_reliability_profiles.id` CASCADE | no | |
| `service_id` | UUID | no | denormalised for history queries |
| `version` | Integer | no | |
| `snapshot` | JSONB | no | profile fields at that version |
| `changed_by` | UUID FK `users.id` SET NULL | yes | |
| `change_summary` | String(500) | no | |
| `created_at` | timestamptz | no | |

- `uq_service_reliability_profile_versions_profile_version (profile_id, version)`
- index `(organization_id, service_id, created_at desc)`

### 3. `reliability_analyses`

One row per on-demand or scheduled analysis run. Never stores secrets; `result`
holds the bounded summary (never more than 50 propagation paths, 200 findings
references).

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `analysis_type` | `ReliabilityAnalysisType` | no | |
| `status` | `ReliabilityAnalysisStatus` | no | |
| `service_id` | UUID FK `services.id` SET NULL | yes | scope service, when applicable |
| `target_type` | String(32) | no | `organization` / `service` / `resource` / `failure_domain` |
| `target_ref` | String(160) | no | node id or resource/service id as string |
| `parameters` | JSONB | no | `{}` | validated request parameters |
| `engine_version` | String(32) | no | e.g. `m16-v1` |
| `inputs_fingerprint` | String(64) | no | SHA-256 of canonical graph / inputs |
| `result` | JSONB | no | `{}` | summary, findings references, data gaps |
| `findings_created` | Integer | no | 0 | new rows created |
| `findings_updated` | Integer | no | 0 | recurrences |
| `stale_candidate_count` | Integer | no | 0 | previously open findings not reproduced |
| `error_message` | Text | yes | | failure reason |
| `requested_by` | UUID FK `users.id` SET NULL | yes | null for scheduler |
| `started_at` | timestamptz | yes | | |
| `completed_at` | timestamptz | yes | | |
| `idempotency_key` | String(160) | yes | | unique per org when non-null |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- partial unique index `uq_reliability_analyses_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- index `(organization_id, analysis_type, created_at desc)`
- index `(organization_id, service_id, created_at desc)`

### 4. `reliability_findings`

The single record of every reliability problem (topology, backup, drill,
recovery). Deduplicated by fingerprint per organisation.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `fingerprint` | String(64) | no | sha256 over finding_type, target_type and target_ref joined by a pipe character |
| `finding_type` | `ReliabilityFindingType` | no | |
| `category` | `ReliabilityFindingCategory` | no | |
| `severity` | `ReliabilityFindingSeverity` | no | |
| `severity_rationale` | String(300) | no | why this severity (deterministic text) |
| `title` | String(200) | no | |
| `summary` | Text | no | plain-language explanation |
| `target_type` | `ReliabilityFindingTargetType` | no | |
| `target_ref` | String(160) | no | stable id or node id |
| `service_id` | UUID FK `services.id` SET NULL | yes | primary service affected |
| `source_type` | `ReliabilityFindingSourceType` | no | |
| `source_id` | UUID | yes | analysis/drill/run/execution id (no FK: polymorphic) |
| `status` | `ReliabilityFindingStatus` | no | `open` |
| `evidence` | JSONB | no | `{}` | facts and assumptions used |
| `data_gaps` | JSONB | no | `[]` | missing inputs that limit the finding |
| `first_seen_at` | timestamptz | no | now() | |
| `last_seen_at` | timestamptz | no | now() | |
| `occurrence_count` | Integer | no | 1 | |
| `acknowledged_by` / `acknowledged_at` | UUID / timestamptz | yes | | |
| `resolved_by` / `resolved_at` | UUID / timestamptz | yes | | |
| `resolution_note` | Text | no | `""` | required to resolve |
| `risk_accepted_by` / `risk_accepted_at` | UUID / timestamptz | yes | | |
| `risk_accepted_until` | timestamptz | yes | | required for `risk_accepted` |
| `risk_acceptance_reason` | Text | no | `""` | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

Constraints and indexes:

- `uq_reliability_findings_org_fingerprint (organization_id, fingerprint)` —
  the dedupe and concurrency backstop; services recover from unique-violation
  races in a savepoint (pattern of `append_timeline_event` in
  `backend/app/services/command_common.py`).
- `ck_reliability_findings_risk_acceptance_until (status <> 'risk_accepted' OR risk_accepted_until IS NOT NULL)`.
- index `(organization_id, status, severity)`
- index `(organization_id, service_id, status)`
- index `(organization_id, target_type, target_ref)`
- index `(organization_id, last_seen_at desc)`

### 5. `resilience_score_snapshots`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `service_id` | UUID FK `services.id` CASCADE | no | |
| `method_version` | String(32) | no | `resilience-v1` |
| `overall_score` | Integer | no | 0–100 |
| `grade` | `ResilienceGrade` | no | A/B/C/D/F derived |
| `confidence` | `ResilienceConfidence` | no | `low` when missing-input weight > 30 |
| `subscores` | JSONB | no | `{availability, redundancy, backup_coverage, recovery_readiness, dependency_resilience, runtime_resilience_controls, observability}` |
| `weights` | JSONB | no | copy of method weights |
| `inputs` | JSONB | no | ids/values used as evidence |
| `data_gaps` | JSONB | no | `[]` |
| `inputs_fingerprint` | String(64) | no | detects unchanged inputs |
| `analysis_id` | UUID FK `reliability_analyses.id` SET NULL | yes | |
| `trigger` | String(32) | no | `manual` / `scheduler` / `event` |
| `computed_at` | timestamptz | no | |
| `created_at` | timestamptz | no | |

- `ck_resilience_score_snapshots_score_range (overall_score BETWEEN 0 AND 100)`
- index `(organization_id, service_id, computed_at desc)`
- index `(organization_id, computed_at desc)`

### 6. `dr_plans`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `name` | String(120) | no | unique per org |
| `description` | Text | no | `""` |
| `status` | `DRPlanStatus` | no | `draft` |
| `recovery_pattern` | `RecoveryPattern` | no | |
| `primary_site` | String(160) | no | |
| `recovery_site` | String(160) | no | |
| `rto_minutes` | Integer | no | check `>= 1` |
| `rpo_minutes` | Integer | no | check `>= 0` |
| `activation_criteria` | Text | no | `""` |
| `runbook_summary` | Text | no | `""` |
| `external_dependencies` | JSONB | no | `[]` of `{name, kind, notes}`; no credentials |
| `owner` | String(120) | no | `""` |
| `version` | Integer | no | current working version, starts 1 |
| `approved_version_id` | UUID FK `dr_plan_versions.id` SET NULL | yes | last approved immutable snapshot |
| `author_id` | UUID FK `users.id` SET NULL | yes | cannot approve own plan |
| `approved_by` / `approved_at` | UUID / timestamptz | yes | denormalised from approved version |
| `review_due_at` | timestamptz | yes | default now + 180 days on approval |
| `drill_cadence_days` | Integer | no | 90 |
| `last_drill_at` | timestamptz | yes | maintained on drill completion |
| `retired_at` | timestamptz | yes | |
| `created_by`, `updated_by` | UUID FK `users.id` SET NULL | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- `uq_dr_plans_org_name (organization_id, name)`
- `ck_dr_plans_rto_positive (rto_minutes >= 1)`
- `ck_dr_plans_rpo_non_negative (rpo_minutes >= 0)`
- index `(organization_id, status)`
- index `(organization_id, review_due_at)`

### 7. `dr_plan_services`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `dr_plan_id` | UUID FK `dr_plans.id` CASCADE | no | |
| `service_id` | UUID FK `services.id` CASCADE | no | |
| `role_in_plan` | String(120) | no | `""` e.g. "primary database consumer" |
| `created_at` | timestamptz | no | |

- `uq_dr_plan_services_plan_service (dr_plan_id, service_id)`
- index `(organization_id, service_id)`

### 8. `dr_plan_versions`

Immutable approved snapshots of a DR plan (header, covered services, linked
recovery plan reference).

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `dr_plan_id` | UUID FK `dr_plans.id` CASCADE | no | |
| `version` | Integer | no | matches `dr_plans.version` at approval |
| `snapshot` | JSONB | no | canonical JSON of plan, services, recovery plan summary |
| `change_summary` | String(500) | no | `""` |
| `submitted_by` | UUID FK `users.id` SET NULL | yes | |
| `approved_by` | UUID FK `users.id` SET NULL | yes | must differ from `submitted_by` and plan `author_id` |
| `approved_at` | timestamptz | no | |
| `created_at` | timestamptz | no | |

- `uq_dr_plan_versions_plan_version (dr_plan_id, version)`
- partial unique index `uq_dr_plan_versions_one_live_approval (dr_plan_id) WHERE is_current IS TRUE`? Decision: not needed; the service keeps `dr_plans.approved_version_id` as the single pointer. Index `(organization_id, dr_plan_id, approved_at desc)` only.

### 9. `recovery_drills`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `dr_plan_id` | UUID FK `dr_plans.id` SET NULL | yes | |
| `dr_plan_version_id` | UUID FK `dr_plan_versions.id` SET NULL | yes | pinned approved version when available |
| `service_id` | UUID FK `services.id` SET NULL | yes | primary service in scope |
| `drill_type` | `DrillType` | no | |
| `title` | String(200) | no | |
| `status` | `DrillStatus` | no | `scheduled` |
| `simulated` | Boolean | no | true for `failover_simulation`; always returned in API |
| `scenario` | JSONB | no | `{}` fault kind, target node/service, depth |
| `scheduled_for` | timestamptz | yes | |
| `started_at` / `completed_at` | timestamptz | yes | |
| `rto_target_minutes` | Integer | yes | from plan/profile at start |
| `rpo_target_minutes` | Integer | yes | |
| `rto_achieved_minutes` | Float | yes | rounded 1 decimal; null when unknown |
| `rpo_achieved_minutes` | Float | yes | |
| `objective_met` | Boolean | yes | null when either value unknown |
| `measured_by` | String(32) | no | `simulation` / `operator_reported` / `none` |
| `outcome_reason` | String(300) | no | `""` |
| `observations` | Text | no | `""` |
| `evidence` | JSONB | no | `{}` | bounded, no secrets |
| `performed_by` | UUID FK `users.id` SET NULL | yes | |
| `created_by` | UUID FK `users.id` SET NULL | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- index `(organization_id, status, scheduled_for)`
- index `(organization_id, dr_plan_id, completed_at desc)`
- index `(organization_id, service_id, completed_at desc)`

### 10. `backup_policies`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `name` | String(120) | no | unique per org |
| `description` | Text | no | `""` |
| `target_type` | `BackupTargetType` | no | |
| `twin_resource_id` | UUID FK `twin_resources.id` SET NULL | yes | optional link to the twin node |
| `service_id` | UUID FK `services.id` SET NULL | yes | owner service |
| `target_locator` | String(500) | no | non-secret object locator (no userinfo or tokens) |
| `connection_id` | UUID FK `integration_connections.id` SET NULL | yes | optional evidence source in the integration platform |
| `backup_type` | `BackupType` | no | `full` |
| `schedule_cron` | String(64) | no | validated 5-field cron |
| `schedule_timezone` | String(64) | no | IANA name, validated via `zoneinfo.available_timezones()` |
| `retention_days` | Integer | no | check `>= 1` |
| `keep_minimum_count` | Integer | no | check `>= 0` | newest successful runs never expired |
| `rpo_minutes` | Integer | no | check `>= 1` |
| `verification_required` | Boolean | no | `true` |
| `verification_max_age_minutes` | Integer | no | check `>= 1` |
| `encryption_required` | Boolean | no | `true` |
| `grace_minutes` | Integer | no | 30 | missed-run threshold |
| `status` | `BackupPolicyStatus` | no | `active` |
| `next_expected_at` | timestamptz | yes | maintained by scheduler |
| `last_success_at` | timestamptz | yes | maintained on run completion |
| `owner` | String(120) | no | `""` |
| `version` | Integer | no | 1 |
| `created_by`, `updated_by` | UUID FK `users.id` SET NULL | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- `uq_backup_policies_org_name (organization_id, name)`
- check constraints for positive retention/RPO/verification age
- index `(organization_id, status)`
- index `(organization_id, next_expected_at)`

Retired or paused policies keep their rows. Policies are never deleted while
runs exist: `backup_runs.policy_id` uses `ON DELETE RESTRICT`.

### 11. `backup_runs`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `policy_id` | UUID FK `backup_policies.id` RESTRICT | no | |
| `status` | `BackupRunStatus` | no | `scheduled` |
| `trigger` | `BackupRunTrigger` | no | `schedule` |
| `backup_type` | `BackupType` | no | copied from policy |
| `scheduled_for` | timestamptz | yes | set for scheduled runs |
| `started_at` / `completed_at` | timestamptz | yes | |
| `duration_seconds` | Integer | yes | check `>= 0` |
| `size_bytes` | BigInteger | yes | check `>= 0` |
| `artifact_uri` | String(1000) | no | `""` | opaque locator, never a credential |
| `checksum_sha256` | String(64) | yes | lowercase hex |
| `external_ref` | String(200) | no | `""` | vendor job id |
| `verification_state` | `BackupVerificationState` | no | `pending` when policy requires verification, else `not_required` |
| `verification_due_at` | timestamptz | yes | `completed_at + verification_max_age_minutes` |
| `verified_at` | timestamptz | yes | latest passing verification time |
| `retention_expires_at` | timestamptz | yes | computed on completion, recomputed on policy retention change |
| `error_code` | String(64) | no | `""` |
| `error_message` | Text | no | `""` |
| `recorded_by` | UUID FK `users.id` SET NULL | yes | actor who recorded/ingested the run |
| `idempotency_key` | String(160) | yes | unique per org when non-null |
| `created_by` | UUID FK `users.id` SET NULL | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

Constraints and indexes:

- partial unique index `uq_backup_runs_policy_scheduled (policy_id, scheduled_for) WHERE scheduled_for IS NOT NULL` — prevents duplicate materialisation of scheduled runs and is the concurrency backstop for the scheduler.
- partial unique index `uq_backup_runs_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.
- `ck_backup_runs_checksum_format (checksum_sha256 IS NULL OR checksum_sha256 ~ '^[0-9a-f]{64}$')`
- `ck_backup_runs_completed_after_started (completed_at IS NULL OR started_at IS NULL OR completed_at >= started_at)`
- index `(organization_id, policy_id, status, scheduled_for desc)`
- index `(organization_id, status, verification_due_at)`
- index `(organization_id, retention_expires_at)`

### 12. `backup_verifications`

Append-only verification attempts.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `backup_run_id` | UUID FK `backup_runs.id` CASCADE | no | |
| `verification_type` | `BackupVerificationType` | no | |
| `method` | `BackupVerificationMethod` | no | |
| `verdict` | `BackupVerificationVerdict` | no | |
| `checksum_observed` | String(64) | yes | required for `checksum` type |
| `details` | JSONB | no | `{}` | check name/outcome pairs; max 64 KB |
| `notes` | Text | no | `""` |
| `evidence_ref` | String(500) | no | `""` | non-secret locator |
| `performed_by` | UUID FK `users.id` SET NULL | yes | |
| `performed_at` | timestamptz | no | |
| `idempotency_key` | String(160) | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- partial unique index `uq_backup_verifications_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- index `(organization_id, backup_run_id, created_at desc)`

### 13. `restore_validations`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `backup_run_id` | UUID FK `backup_runs.id` SET NULL | yes | source backup |
| `backup_policy_id` | UUID FK `backup_policies.id` SET NULL | yes | |
| `drill_id` | UUID FK `recovery_drills.id` SET NULL | yes | |
| `service_id` | UUID FK `services.id` SET NULL | yes | |
| `status` | `RestoreValidationStatus` | no | `queued` |
| `isolated_target` | String(300) | no | description of the isolated restore target; no credentials |
| `started_at` / `completed_at` | timestamptz | yes | |
| `consistent_point_at` | timestamptz | yes | data point restored to |
| `failure_declared_at` | timestamptz | yes | reference time for RPO |
| `rto_target_minutes` | Integer | yes | |
| `rpo_target_minutes` | Integer | yes | |
| `rto_achieved_minutes` | Float | yes | derived: `(completed_at - started_at)` |
| `rpo_achieved_minutes` | Float | yes | derived: `max(0, failure_declared_at - consistent_point_at)` |
| `objective_met` | Boolean | yes | null unless both known |
| `validation_checks` | JSONB | no | `[]` of `{name, outcome, detail}` |
| `results` | JSONB | no | `{}` |
| `evidence` | JSONB | no | `{}` |
| `performed_by` | UUID FK `users.id` SET NULL | yes | |
| `created_by` | UUID FK `users.id` SET NULL | yes | |
| `idempotency_key` | String(160) | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- partial unique index `uq_restore_validations_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- index `(organization_id, status, created_at desc)`
- index `(organization_id, backup_run_id)`

### 14. `recovery_plans`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `dr_plan_id` | UUID FK `dr_plans.id` SET NULL | yes | |
| `service_id` | UUID FK `services.id` SET NULL | yes | optional single-service scope |
| `name` | String(120) | no | unique per org |
| `description` | Text | no | `""` |
| `status` | `RecoveryPlanStatus` | no | `draft` |
| `version` | Integer | no | 1; increments on each approval |
| `estimated_rto_minutes` | Integer | no | computed from step DAG longest path |
| `estimated_rpo_minutes` | Integer | no | copied from DR plan or declared |
| `activation_conditions` | Text | no | `""` |
| `author_id` | UUID FK `users.id` SET NULL | yes | |
| `approved_by` / `approved_at` | UUID / timestamptz | yes | approver ≠ author |
| `created_by`, `updated_by` | UUID FK `users.id` SET NULL | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- `uq_recovery_plans_org_name (organization_id, name)`
- index `(organization_id, status)`

### 15. `recovery_steps`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `recovery_plan_id` | UUID FK `recovery_plans.id` CASCADE | no | |
| `step_order` | Integer | no | unique within plan, check `>= 1` |
| `name` | String(160) | no | |
| `description` | Text | no | `""` |
| `step_type` | `RecoveryStepType` | no | |
| `depends_on` | JSONB | no | `[]` list of step UUIDs in the same plan; DAG validated in engine |
| `expected_duration_minutes` | Integer | no | check `>= 0` |
| `is_optional` | Boolean | no | `false` |
| `is_automated` | Boolean | no | `false`; API rejects `true` (v1 manual only) |
| `assignee_role` | String(64) | no | `""` |
| `required_permission` | String(64) | no | `""` informational; enforcement uses the caller's permission |
| `validation_criteria` | Text | no | `""` |
| `linked_remediation_action_id` | UUID FK `remediation_actions.id` SET NULL | yes | reference only; never executed by M16 |
| `linked_command_template_id` | UUID FK `communication_templates.id` SET NULL | yes | reference only |
| `captures_data_point` | Boolean | no | `false` |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- `uq_recovery_steps_plan_order (recovery_plan_id, step_order)`
- index `(organization_id, recovery_plan_id)`

### 16. `recovery_executions`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `recovery_plan_id` | UUID FK `recovery_plans.id` RESTRICT | no | |
| `plan_version` | Integer | no | plan version at start |
| `plan_snapshot` | JSONB | no | pinned plan header and ordered step definitions at creation |
| `drill_id` | UUID FK `recovery_drills.id` SET NULL | yes | |
| `incident_id` | UUID FK `incidents.id` SET NULL | yes | optional |
| `mode` | `RecoveryExecutionMode` | no | `guided_manual` |
| `status` | `RecoveryExecutionStatus` | no | `planned` |
| `started_by` | UUID FK `users.id` SET NULL | yes | requester |
| `approved_by` / `approved_at` | UUID / timestamptz | yes | approver ≠ `started_by` |
| `failure_declared_at` | timestamptz | yes | for RTO/RPO reference |
| `started_at` / `completed_at` | timestamptz | yes | |
| `paused_at` | timestamptz | yes | |
| `paused_reason` | String(300) | no | `""` |
| `abort_reason` | String(300) | no | `""` |
| `current_step_id` | UUID FK `recovery_steps.id` SET NULL | yes | convenience pointer |
| `rto_target_minutes` | Integer | yes | from pinned DR plan / recovery plan |
| `rpo_target_minutes` | Integer | yes | |
| `rto_achieved_minutes` | Float | yes | `(completed_at - started_at)` |
| `rpo_achieved_minutes` | Float | yes | from supplied data point |
| `objective_met` | Boolean | yes | null when either unknown |
| `notes` | Text | no | `""` |
| `idempotency_key` | String(160) | yes | |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- partial unique index `uq_recovery_executions_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- `ck_recovery_executions_no_self_approval (approved_by IS NULL OR started_by IS NULL OR approved_by <> started_by)`
- index `(organization_id, incident_id)`
- index `(organization_id, status)`
- index `(organization_id, drill_id)`

### 17. `recovery_step_executions`

One row per plan step, materialised when the execution is created, with snapshot
fields so later plan edits do not rewrite history.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `execution_id` | UUID FK `recovery_executions.id` CASCADE | no | |
| `step_id` | UUID FK `recovery_steps.id` SET NULL | yes | |
| `step_order` | Integer | no | snapshot |
| `step_name` | String(160) | no | snapshot |
| `step_type` | `RecoveryStepType` | no | snapshot |
| `depends_on` | JSONB | no | snapshot list of `step_id` values |
| `is_optional` | Boolean | no | snapshot |
| `status` | `RecoveryStepStatus` | no | `pending` |
| `outcome` | `RecoveryStepOutcome` | yes | set on completion |
| `started_at` / `completed_at` | timestamptz | yes | |
| `completed_by` | UUID FK `users.id` SET NULL | yes | |
| `attempts` | Integer | no | 0 |
| `notes` | Text | no | `""` | required for completion |
| `evidence` | JSONB | no | `{}` | required for `verification` and `evidence_capture` step types |
| `created_at`, `updated_at` | timestamptz | no | mixin |

- `uq_recovery_step_executions_exec_step (execution_id, step_id)`
- index `(organization_id, execution_id, step_order)`

### 18. `service_resilience_controls`

The control register for runtime resilience (module C). One row per service,
control type and target reference. Records expectation, observation and
recommendation; also records an external change only as a human attestation
with evidence.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | UUID | no | uuid4 | PK |
| `organization_id` | UUID FK `organizations.id` CASCADE | no | | tenant |
| `service_id` | UUID FK `services.id` CASCADE | no | | |
| `control_type` | `ResilienceControlType` | no | | |
| `target_ref` | String(160) | no | `""` | specific target (route, dependency, instance); empty = service-wide |
| `expectation` | JSONB | no | `{}` | expected settings or posture |
| `observed_value` | JSONB | yes | | observed runtime value from evidence |
| `observation_source` | `ControlObservationSource` | no | `unknown` | `unknown` never yields `compliant` |
| `assessment_status` | `ResilienceControlStatus` | no | `unknown` | |
| `recommendation` | Text | no | `""` | advisory recommendation text, max 2,000 chars |
| `recommended_config` | JSONB | no | `{}` | suggested configuration; never applied by SENTINEL |
| `recommendation_applied` | Boolean | no | `false` | human attestation that the change was made externally |
| `applied_by` | UUID FK `users.id` SET NULL | yes | | |
| `applied_at` | timestamptz | yes | | |
| `applied_evidence` | JSONB | yes | | external change record (ticket, PR, config diff summary); <= 64 KB |
| `evidence` | JSONB | no | `{}` | evidence refs and attestation; <= 64 KB |
| `assessed_by` | UUID FK `users.id` SET NULL | yes | | |
| `assessed_at` | timestamptz | yes | | |
| `version` | Integer | no | 1 | optimistic locking |
| `created_at`, `updated_at` | timestamptz | no | now() | mixin |

Constraints and indexes:

- `uq_service_resilience_controls_org_service_type_target (organization_id, service_id, control_type, target_ref)`
- index `(organization_id, service_id, assessment_status)`
- check `ck_service_resilience_controls_applied_evidence (NOT recommendation_applied OR applied_evidence IS NOT NULL)`
- check `ck_service_resilience_controls_applied_actor (NOT recommendation_applied OR applied_by IS NOT NULL)`

### 19. `resilience_experiments`

Governed, simulation-only resilience tests (module H). No row can represent
real production fault injection.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | UUID | no | uuid4 | PK |
| `organization_id` | UUID FK `organizations.id` CASCADE | no | | tenant |
| `name` | String(160) | no | | |
| `description` | Text | no | `""` | max 2,000 chars |
| `experiment_type` | `ResilienceExperimentType` | no | | |
| `fault_kind` | String(32) | no | | validated at schema against `FAULT_KINDS` in `backend/app/twin/simulation.py` |
| `target_instance` | String(160) | no | | node id in the twin graph |
| `service_id` | UUID FK `services.id` SET NULL | yes | | |
| `dr_plan_id` | UUID FK `dr_plans.id` SET NULL | yes | | |
| `drill_id` | UUID FK `recovery_drills.id` SET NULL | yes | | |
| `scope` | JSONB | no | `{}` | computed by engine at create; frozen at start |
| `preconditions` | JSONB | no | `[]` | structured checks evaluated at start |
| `blast_radius_limit` | JSONB | no | | `{max_nodes: int, max_critical_services: int}` |
| `approval_policy` | `ExperimentApprovalPolicy` | no | `operate_sufficient_simulation` | |
| `status` | `ExperimentStatus` | no | `draft` | |
| `abort_conditions` | JSONB | no | `[]` | checked each simulated tick |
| `recovery_verified` | Boolean | yes | | null until completion |
| `recovery_verification` | JSONB | no | `{}` | |
| `evidence` | JSONB | no | `{}` | <= 64 KB |
| `simulated` | Boolean | no | `true` | must be true |
| `requested_by` | UUID FK `users.id` SET NULL | yes | | |
| `approved_by` | UUID FK `users.id` SET NULL | yes | | |
| `approved_at` | timestamptz | yes | | |
| `started_at` | timestamptz | yes | | |
| `completed_at` | timestamptz | yes | | |
| `abort_reason` | String(300) | no | `""` | |
| `failure_reason` | String(300) | no | `""` | |
| `idempotency_key` | String(160) | yes | | partial unique per org |
| `created_at`, `updated_at` | timestamptz | no | now() | mixin |

Constraints and indexes:

- `ck_resilience_experiments_simulation_only (simulated IS TRUE)`
- `ck_resilience_experiments_no_self_approval (approved_by IS NULL OR requested_by IS NULL OR approved_by <> requested_by)`
- `ck_resilience_experiments_blast_radius (blast_radius_limit ? 'max_nodes' AND blast_radius_limit ? 'max_critical_services')`
- `uq_resilience_experiments_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- index `(organization_id, status)`
- index `(organization_id, service_id)`
- index `(organization_id, experiment_type)`

### 20. `resilience_experiment_events`

Append-only event log for experiments (created, approved, started, tick,
abort_condition_met, aborted, completed, failed, incident_linked).

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `organization_id` | UUID | no | tenant |
| `experiment_id` | UUID FK `resilience_experiments.id` CASCADE | no | |
| `seq` | Integer | no | monotonic per experiment starting at 1 |
| `event_type` | String(48) | no | |
| `message` | Text | no | |
| `data` | JSONB | no | bounded summary, <= 16 KB |
| `created_at` | timestamptz | no | |

- `uq_resilience_experiment_events_experiment_seq (experiment_id, seq)`
- index `(organization_id, experiment_id, seq)`

### 21. `reliability_insights`

Advisory AI or deterministic-fallback resilience insights (module I). Stores
deterministic facts separately from narrative so the UI can render evidence
without the model. Never mutates any other table.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | UUID | no | uuid4 | PK |
| `organization_id` | UUID FK `organizations.id` CASCADE | no | | tenant |
| `insight_type` | `InsightType` | no | | |
| `status` | `InsightStatus` | no | `queued` | |
| `scope_type` | String(32) | no | | `service`, `resource`, `drill`, `experiment`, `analysis`, `organization` |
| `scope_ref` | String(160) | no | `""` | |
| `service_id` | UUID FK `services.id` SET NULL | yes | | |
| `deterministic_facts` | JSONB | no | `{}` | engine-computed facts; never model-generated |
| `evidence` | JSONB | no | `[]` | allowlisted evidence refs only; <= 64 KB |
| `narrative` | Text | no | `""` | model explanation or deterministic fallback; max 8,000 chars |
| `recommendations` | JSONB | no | `[]` | `[{title, rationale, evidence, confidence}]` |
| `uncertainty` | Text | no | `""` | model or fallback statement of uncertainty |
| `limitations` | JSONB | no | `[]` | known information limits |
| `partial_evidence` | Boolean | no | `false` | true when an evidence ref was dropped |
| `ai_generated` | Boolean | no | `false` | false for deterministic fallback |
| `provider` | String(64) | no | `""` | |
| `model_label` | String(120) | no | `""` | |
| `degraded_reason` | String(300) | no | `""` | e.g. `llm_unavailable`, `prompt_guard_rejected` |
| `requested_by` | UUID FK `users.id` SET NULL | yes | | |
| `completed_at` | timestamptz | yes | | |
| `error_message` | String(500) | no | `""` | |
| `idempotency_key` | String(160) | yes | | partial unique per org |
| `created_at`, `updated_at` | timestamptz | no | now() | mixin |

Constraints and indexes:

- `uq_reliability_insights_org_idempotency (organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL`
- index `(organization_id, insight_type, created_at desc)`
- index `(organization_id, service_id, created_at desc)`
- check `ck_reliability_insights_completed_has_output (status <> 'completed' OR narrative <> '' OR jsonb_array_length(recommendations) > 0)`

## State machines

### Reliability finding (`reliability_findings.status`)

```mermaid
stateDiagram-v2
    [*] --> open
    open --> acknowledged: acknowledge
    acknowledged --> open: reopen
    open --> resolved: resolve (note required)
    acknowledged --> resolved: resolve (note required)
    open --> risk_accepted: accept risk (reason + until)
    risk_accepted --> open: expired or reopened
    resolved --> open: recurrence (analysis sees it again)
```

Every transition records actor and timestamp; `risk_accepted` requires
`risk_accepted_until`; the scheduler reopens expired acceptances. A recurrence
of an `open`/`acknowledged` finding only updates `last_seen_at` and
`occurrence_count`.

### Backup run (`backup_runs.status`)

```mermaid
stateDiagram-v2
    [*] --> scheduled: scheduler materialises
    [*] --> running: manual or connector run recorded
    scheduled --> running: start recorded
    scheduled --> missed: grace elapsed without start
    scheduled --> cancelled: cancelled
    running --> succeeded: completion recorded
    running --> failed: failure recorded
    succeeded --> expired: retention reached
    failed --> [*]
    missed --> [*]
    cancelled --> [*]
    expired --> [*]
```

`verification_state` evolves independently on `succeeded` rows:
`not_required` (policy does not require verification) or `pending` (set at
completion) → `passed` / `failed` / `inconclusive` following the newest
verification row. An `inconclusive` verdict leaves the run unverified for
compliance and triggers a follow-up reminder.

### Backup verification (append-only)

No state updates; each row is immutable. The parent run's `verification_state`
is the projection of the newest row.

### DR plan (`dr_plans.status`)

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> in_review: submit
    in_review --> draft: request changes
    in_review --> approved: approve (approver != author)
    approved --> draft: edit working copy (version + 1, approved snapshot kept)
    draft --> retired: retire
    in_review --> retired: retire
    approved --> retired: retire
    retired --> [*]
```

`approved_version_id` always points to the latest approved immutable
`dr_plan_versions` row. Editing an approved plan moves the working row to
`draft` and increments `version` while the approved snapshot remains valid for
drills and executions until the new version is approved.

### Recovery drill (`recovery_drills.status`)

```mermaid
stateDiagram-v2
    [*] --> scheduled
    scheduled --> in_progress: start
    scheduled --> cancelled: cancel
    in_progress --> passed: objective met
    in_progress --> failed: objective missed or did not recover
    in_progress --> inconclusive: RTO or RPO unknown
    in_progress --> cancelled: cancel
    passed --> [*]
    failed --> [*]
    inconclusive --> [*]
    cancelled --> [*]
```

### Restore validation (`restore_validations.status`)

`queued → running → passed | failed | inconclusive`; `queued | running →
aborted`. A validation linked to a drill updates `recovery_drills` outcome when
the drill is completed.

### Recovery plan (`recovery_plans.status`)

`draft → approved → retired`. Approve requires `reliability:approve` and the
approver must differ from `author_id`. Editing an approved plan returns it to
`draft` and increments `version` at next approval; in-flight executions are
isolated by `recovery_executions.plan_snapshot`.

### Recovery execution (`recovery_executions.status`)

```mermaid
stateDiagram-v2
    [*] --> planned: create
    planned --> awaiting_approval: start without reliability:approve
    planned --> in_progress: start with reliability:approve
    planned --> aborted: abort
    awaiting_approval --> in_progress: approve (approver != started_by)
    awaiting_approval --> aborted: abort
    in_progress --> paused: pause
    paused --> in_progress: resume
    in_progress --> completed: all required steps completed
    in_progress --> failed: required step failed or marked failed
    in_progress --> aborted: abort
    paused --> aborted: abort
    completed --> [*]
    failed --> [*]
    aborted --> [*]
```

All transitions lock the execution row (`SELECT ... FOR UPDATE`). The
`completed` transition recomputes `rto_achieved_minutes` and requires every
required step to be `completed` or `skipped`.

### Recovery step execution (`recovery_step_executions.status`)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> ready: all dependencies completed or skipped
    blocked --> ready: blocking dependency resolved
    ready --> in_progress: start step
    in_progress --> completed: outcome success
    in_progress --> failed: outcome failure
    ready --> skipped: optional skip
    in_progress --> skipped: optional skip
```

`blocked` is used when a dependency failed and the execution is still active
(optional branches): the step stays blocked and is reported in the response.
The service persists material `pending → ready` transitions when dependencies
change; `ready` is never inferred only in the response without a row update,
so the execution history is reconstructable.

### Resilience experiment (`resilience_experiments.status`)

```mermaid
stateDiagram-v2
    [*] --> draft: created (simulated = true)
    [*] --> awaiting_approval: approval_policy = approve_required
    draft --> approved: start (operate, preconditions and blast radius pass)
    awaiting_approval --> approved: approve (approver != requester)
    approved --> running: start (operate)
    running --> completed: complete (recovery verified or not)
    running --> failed: complete with failure
    draft --> aborted: abort
    awaiting_approval --> aborted: abort
    approved --> aborted: abort
    running --> aborted: abort or abort_condition_met
    completed --> [*]
    failed --> [*]
    aborted --> [*]
```

Only `start` moves a row to `running`; the start endpoint re-checks the
preconditions, recomputes blast radius against the frozen limit, and rejects
with `409` or `422` without changing status when a check fails. `approve` is
denied for the requester. Every transition and each executed simulation tick
appends to `resilience_experiment_events` with the next `seq`.

### Resilience control (`service_resilience_controls.assessment_status`)

Not a workflow state but a recomputed assessment: `unknown` → `compliant` or
`gap` (or `not_applicable`) when evidence is recorded; any change back to
`unknown` is only possible when evidence is cleared, which removes the
attestation rather than editing history. `recommendation_applied` is always a
separate human attestation and never changes `assessment_status` on its own.

### Reliability insight (`reliability_insights.status`)

`queued` → `completed` (model answer accepted or deterministic fallback
stored, `degraded_reason` set when fallback) or → `failed` (unexpected error;
`error_message` set). Terminal states are final; a new request creates a new
row.

## Retention, evidence and privacy

Proposed retention (constants in `backend/app/reliability/constants.py`,
documented for operators; changing them is a config change in Phase 2):

| Data | Retention | Deletion behaviour |
|---|---|---|
| `reliability_analyses` | 180 days | scheduler prunes rows; finding rows persist |
| `resilience_score_snapshots` | 180 days, keeping at least the newest snapshot per service | scheduler prunes |
| `reliability_findings` | while open; 24 months after resolution/risk acceptance | scheduler prunes closed rows older than the window |
| `backup_runs` | 24 months after completion | rows marked `expired` at retention end, then pruned after the 24-month record window; external artifacts are never touched |
| `backup_verifications`, `restore_validations` | same as linked run/drill, never shorter than 24 months | pruned with parent or by the same window |
| `dr_plans`, `dr_plan_versions` | indefinite while the organisation exists | only `retired` plans may be deleted, and only with no drill history |
| `recovery_drills`, `recovery_executions`, `recovery_step_executions` | indefinite (audit evidence) | not auto-pruned |
| `service_reliability_profile_versions` | indefinite | cascade with profile |
| `service_resilience_controls` | while the service exists | cascade with service; no separate pruning |
| `resilience_experiments`, `resilience_experiment_events` | indefinite (audit evidence) | not auto-pruned; events cascade with the experiment only on explicit delete, which is not exposed by the API |
| `reliability_insights` | 12 months | scheduler prunes; no cascade into any other table |
| Security audit events | unchanged (existing policy in `security_audit.py`) | unchanged |

Privacy and secret handling:

- No credentials, connection strings, tokens or personal data belong in
  `artifact_uri`, `target_locator`, `evidence`, `details`, `notes` or
  `external_dependencies`. Schema validators reject `userinfo@` in URIs and
  key names matching `password`, `secret`, `token`, `api_key`, `private_key`
  in evidence JSON.
- Actors are stored by user id FK; serializers expose id and e-mail only where
  existing endpoints already do (audit/detail views), not in public lists.
- `source_id`, `incident_id`, `drill_id` are plain UUIDs where polymorphic to
  avoid circular FKs; tenant validation happens in the service before insert.

## Migration plan (Phase 2)

- One migration:
  `backend/alembic/versions/<rev>_milestone_16_reliability_resilience_dr.py`,
  `down_revision = "fa34b07874e6"` (Milestone 15 head), `branch_labels = None`,
  `depends_on = None`.
- `upgrade()` creates the 21 tables in dependency order:
  1. `service_reliability_profiles`, `service_reliability_profile_versions`
  2. `reliability_analyses`, `reliability_findings`, `resilience_score_snapshots`
  3. `dr_plans`, `dr_plan_services`, `dr_plan_versions`, `recovery_drills`
  4. `backup_policies`, `backup_runs`, `backup_verifications`,
     `restore_validations`
  5. `recovery_plans`, `recovery_steps`, `recovery_executions`,
     `recovery_step_executions`
  6. `service_resilience_controls`, `resilience_experiments`,
     `resilience_experiment_events`, `reliability_insights`
  using `sa.Enum(..., native_enum=False, length=32)` for every enum column (as
  the M15 migration does), then indexes and check constraints.
- `downgrade()` drops tables in reverse order. No data backfill; all tables are
  new and no existing table is altered.
- Deployment order: `alembic upgrade head` against `sentinel_test` and
  `sentinel` (commands in `docs/ENGINEERING_STATUS.md`), then backend, then
  frontend. New routes are additive; no existing route changes.
- Rollback: application rollback is sufficient before any rows exist; after
  rows exist, `downgrade -1` drops the M16 tables (documented as data loss for
  M16 records only) and leaves M15 and earlier tables untouched.

## Data-related test requirements

- Migration test: upgrade to head, assert all 21 tables, named unique indexes,
  check constraints and FK delete rules exist; downgrade one revision and
  assert only M16 tables are removed.
- Constraint tests: duplicate profile per service, duplicate finding
  fingerprint race (two parallel sessions), duplicate scheduled backup run,
  self-approval check on recovery execution and on resilience experiment,
  duplicate control upsert by `(service_id, control_type, target_ref)`,
  `simulated IS TRUE` check rejecting `simulated = false` at the database
  level, idempotency key replay for experiments and insights.
- Cascade tests: deleting a service removes its profile and plan links, removes
  its resilience controls, sets finding/backup/experiment/insight service
  references to NULL where designed, and never deletes executions, experiment
  or drill history.
- Tenant tests: every list/detail query filters by `organization_id`; a
  cross-tenant id returns `404`; a cross-tenant service, plan, drill or
  experiment id in a write body is rejected.
- Retention tests: insights older than 12 months are pruned; experiments and
  their events are never auto-pruned.
