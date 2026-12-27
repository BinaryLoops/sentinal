# SENTINEL Milestone 3 — Intelligent Operations Engine

This document describes how the Milestone 3 detection, correlation, root cause analysis
and investigation features are built, and the boundaries of what they do.

## Scope

Milestone 3 turns raw telemetry and alerts into explainable operational intelligence:

1. **Intelligent detection** — static thresholds, statistical anomalies, rate-of-change,
   forecast and missing-telemetry detection.
2. **Alert normalization and deduplication** — stable fingerprints per finding so repeated
   evaluations update the same alert instead of creating duplicates.
3. **Alert correlation** — related alerts are grouped and linked to a single incident.
4. **Root cause analysis** — ranked, explainable hypotheses built from evidence.
5. **AI investigation** — an optional LLM summary validated against the evidence set, with
   a deterministic report always available as the fallback.
6. **Operations UI** — detection history, correlated alert groups, service topology,
   incident intelligence panels, dependencies and per-service detection settings.

All analysis is read-only: nothing in this milestone executes remediation, changes
infrastructure or calls an external system other than the optional configured LLM provider.

## Data model

Added by migration `3f7a35f59228_milestone_3_intelligence_engine.py`:

- `detection_events` — one row per active or resolved finding (service/target, metric,
  kind, status, severity, title, message, value, baseline, score, JSON evidence,
  fingerprint, `detected_at`, `last_seen_at`, `resolved_at`, `alert_id`).
- `service_dependencies` — directed edges (`service_id` → `depends_on_service_id`) with an
  optional description; self-dependencies and duplicates are rejected.
- `detection_configs` — per-service overrides of detection thresholds and
  statistical parameters (JSON), merged over server defaults.
- `investigations` — stored investigation reports (trigger, status, provider, model,
  `llm_used`, summary, likely root cause, confidence, hypotheses, evidence,
  recommendations, missing information, limitations, duration).
- Alerts gained deduplication/occurrence fields (`fingerprint`, `occurrences`,
  `first_seen_at`, `last_seen_at`) and incidents gained `confidence`, `correlation` and
  `investigation_status`.

## Detection engine

`app/services/detection.py` evaluates stored metric samples per target and metric on each
telemetry collection (and on demand via `POST /intelligence/detection/run`):

- **Threshold** — CPU, memory and disk percentages over configured thresholds.
- **Statistical anomaly** — robust Z-score of the latest value against an EWMA baseline
  and median absolute deviation; requires a minimum number of baseline samples.
- **Rate of change** — per-minute change of a metric over the recent window.
- **Forecast** — linear projection of usage to the configured horizon; flags projected
  exhaustion.
- **Missing telemetry** — no samples for a target across consecutive collection cycles.

Findings are keyed by a stable fingerprint and written to `detection_events`. Active
findings create or update a normalized alert; findings that clear are resolved and their
alerts resolve too. Threshold and statistical kinds can be tuned per service; static
threshold breach of the alert engine remains the highest-priority signal.

## Normalization and deduplication

`app/services/alert_normalize.py` maps every finding (from the alert engine, simulator,
Alertmanager ingestion or detection) to a canonical rule, severity and fingerprint.
Repeated alerts with the same fingerprint update occurrence count and last-seen time
rather than creating a second alert.

## Correlation

`app/services/correlation.py` scores pairs of open alerts using weighted, explainable
factors:

- **Time proximity** — alerts within the configured correlation window.
- **Service relationship** — the same service, or services connected through dependencies.
- **Infrastructure topology** — alerts on targets linked to related services, or on the
  same shared resource/instance (for example a shared host or database).
- **Shared resource symptoms** — matching metric/resource signatures.
- **Related incident history** — prior alerts or incidents with the same services,
  fingerprints or resources.

Each factor reports its score, weight, contribution and a human-readable detail, so the
correlation summary and edges shown in the UI explain why alerts were grouped.
Correlated open alerts join the existing incident instead of creating a new one for the
same underlying failure.

## Root cause analysis

`app/services/rca.py` collects evidence (alerts, detection events, metric samples,
dependencies, check results, incident history, logs-free structured context) and ranks
hypothesis candidates such as resource exhaustion, dependency failure, database
connectivity failure, recent change, telemetry loss and multiple related service failures.
Each candidate carries confidence, rationale, supporting and contradicting evidence ids,
affected components and missing information. The ranking is deterministic and always runs.

## AI investigation

`app/services/ai_investigator.py` produces a structured report:

- The deterministic investigation summary is always generated.
- When an LLM provider is configured (`AI_PROVIDER`, `AI_API_KEY`, `AI_BASE_URL`,
  `AI_MODEL`), the model receives only the incident context and bounded evidence items and
  must return structured JSON.
- Model output is validated: cited evidence ids must exist in the supplied evidence set,
  confidence must be within range, and required fields must be present. Invalid or
  unavailable provider responses fall back to the deterministic report (`llm_used=false`).
- Reports are stored in `investigations` and shown newest-first on the incident page.

Suggested diagnostics are read-only queries or checks for an operator; none are executed
automatically. The API key is read from environment/vault only and is never returned to
the client.

## API additions

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/services/{id}/dependencies` | Directed dependencies of a service |
| POST | `/services/{id}/dependencies` | Add a dependency edge |
| DELETE | `/services/{id}/dependencies/{dependency_id}` | Remove a dependency edge |
| GET, PUT | `/services/{id}/detection-config` | Per-service detection overrides and effective values |
| GET | `/intelligence/detection-events` | Detection event history (filter: `status`, `kind`, `service_id`, `target_id`, pagination) |
| POST | `/intelligence/detection/run` | Run detection across targets now |
| GET | `/intelligence/alert-groups` | Correlated groups of open alerts with explanations |
| GET | `/intelligence/topology` | Service nodes and dependency edges |
| GET | `/incidents/{id}/intelligence` | Correlation, root causes, evidence, affected components |
| GET | `/incidents/{id}/investigations` | Investigation reports, newest first |
| POST | `/incidents/{id}/investigate` | Run a deterministic (+ optional AI) investigation |
| POST | `/incidents/{id}/correlate` | Recompute incident correlation |

## Frontend

- **Intelligence page** (`/intelligence`): run detection, filter detection event history,
  inspect correlated alert groups with their factor explanations, and view the service
  topology.
- **Incident detail page**: investigation panel (run/re-investigate, summary, confidence
  meter, hypotheses, read-only diagnostic suggestions, limitations), root cause candidate
  cards, correlation explanation, evidence explorer with structured details, related
  service topology, and the investigation timeline.
- **Service detail page**: manage dependencies and per-service detection settings.
- Confidence is shown both as a percentage and as a labelled meter; colours are not the
  only signal.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DETECTION_ENABLED` | `true` | Enable the detection engine during collection |
| `DETECTION_LOOKBACK_MINUTES` | `120` | Sample window analysed per metric |
| `DETECTION_EWMA_ALPHA` | `0.3` | EWMA baseline smoothing factor |
| `DETECTION_ANOMALY_SIGMA` | `3.0` | Robust Z-score threshold |
| `DETECTION_MIN_BASELINE_SAMPLES` | `8` | Samples required before statistical detection |
| `DETECTION_RATE_OF_CHANGE_PCT_PER_MIN` | `25.0` | Rate-of-change trigger |
| `DETECTION_FORECAST_HORIZON_MINUTES` | `30` | Forecast horizon |
| `DETECTION_MISSING_TELEMETRY_CYCLES` | `3` | Missed cycles before missing-telemetry findings |
| `DETECTION_CPU_THRESHOLD`, `DETECTION_MEMORY_THRESHOLD`, `DETECTION_DISK_THRESHOLD` | `80` / `85` / `85` | Static percentage thresholds |
| `CORRELATION_WINDOW_MINUTES` | `30` | Time window for correlating alerts |
| `CORRELATION_MIN_SCORE` | `0.5` | Minimum score to link two alerts |
| `AI_PROVIDER` | `none` | LLM provider (`none` keeps investigations deterministic) |
| `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL` | empty | Provider credentials, endpoint and model |
| `AI_TIMEOUT_SECONDS`, `AI_MAX_EVIDENCE` | `20` / `40` | Provider timeout and evidence bound |

Per-service overrides stored in the database take precedence over these defaults.

## Limitations and boundaries

- Detection works on metrics already stored by the telemetry collector; there are no log
  or trace inputs.
- Correlation factors are heuristic weights tuned for clear explanations, not a learned
  model.
- The LLM is optional and only summarises supplied evidence; without a provider the
  deterministic report is the full output. Network access to providers must be allowed by
  the deployment environment.
- There is no automatic remediation, approval workflow or feedback loop that learns from
  operator decisions.
- Detection runs in-process on collection and on demand; there is no separate queue or
  worker.
