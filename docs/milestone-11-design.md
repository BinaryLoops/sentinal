# Milestone 11 — advanced AIOps, predictive intelligence and continuous learning

Predictive intelligence is **advisory only**: every risk, forecast and anomaly carries `advisory=true` and `creates_incident=false`. Predictions never create alerts, incidents or remediation plans on their own; they are passed to the AI investigator as advisory context and shown on the Predictive page.

## Modules (`backend/app/predictive/`)

- `statistics.py` — deterministic statistics: OLS trend fit, robust z-scores, change-point detection (mean shift between windows), PSI and simple forecast with an uncertainty interval. No numeric dependency beyond the standard library.
- `baseline.py` — behaviour profiles per target and metric: quantiles, robust spread, hourly and weekday buckets, trend. `deviation()` scores a point against the time-of-day baseline; `profile_deviation_zscore()` returns that score for a profile and timestamp.
- `forecast.py` — risk specifications (`cpu_saturation`, `memory_saturation`, `disk_saturation`, `network_saturation`, latency and error-rate increases), threshold-crossing forecasts, capacity exhaustion ETA and `RiskFinding` classification with probability, confidence, horizon, predicted value, threshold and bounds. Flat and short series degrade gracefully.
- `anomaly.py` — multivariate anomaly scoring against the learned baseline with sustained-detection and suppression rules.
- `drift.py` — feature-distribution drift snapshots (PSI, mean shift) with `stable` / `watch` / `drift` thresholds.
- `topology.py` — dependency-aware risk prioritisation and common failure domains (blast radius).
- `engine.py` — `run_analysis` (profiles, target/service risk evaluation, upsert/resolve risks, anomalies, drift), `overview`, `target_forecast`, `capacity_overview`, `topology_view` and listing helpers.
- `feedback.py` — human feedback labels on risks and anomalies; stored as labelled outcomes for evaluation, never applied to model parameters automatically.
- `registry.py` and `evaluation.py` — model registry (`failure-risk-forecaster`) with versions `candidate → active → retired`, a deterministic evaluation harness (seeded synthetic scenarios with precision/recall/lead time and a validation gate), promotion only after an operator/admin action, and rollback. No automatic promotion.
- `backend/evaluation/milestone-11.json` — stored evaluation dataset definition used by the harness.

## API (`/api/v1/predictive`)

Overview, analyze, risks, anomalies, profiles, target forecast, capacity, topology, models, model events, register candidate, evaluate, promote, rollback, evaluations, drift and feedback. RBAC permissions: `predictive:read`, `predictive:run`, `predictive:feedback`, `predictive:model_manage`. All routes are covered in `app/security/route_policy.py`.

## Frontend

The **Predictive** page (`/predictive`) shows open predicted risks with evidence and feedback buttons (confirm / false positive), capacity exhaustion forecasts with uncertainty charts, a forecast explorer (target + metric + horizon), behaviour profiles, anomaly history, model versions and evaluation gate, and drift indicators. Observed values, predicted values and confidence intervals are labelled separately; the page states clearly that predictions are advisory.

## Boundaries

- Forecasts are deterministic statistical models (trend + time-of-day profile + uncertainty band), not trained neural networks; the registry's evaluation harness runs on deterministic seeded scenarios rather than production outcomes.
- Analysis runs on demand (`POST /predictive/analyze`) and is not scheduled automatically; historical accuracy is tracked through the feedback labels and evaluation records.
- Drift snapshots are computed from stored telemetry samples; with fewer than 48 points a series is skipped.
