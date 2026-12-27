# SENTINEL architecture review (post Milestone 2)

Short, actionable review of the current implementation. Items marked **Now** were addressed during Milestone 2 validation; the rest are recommendations for later phases.

## Addressed in Milestone 2

- **Environment-proxy crashes** — httpx 0.29 parses proxy environment variables into client mounts; a malformed workspace proxy caused `InvalidURL` and broke Prometheus collection and HTTP probes. Both clients now use `trust_env=False`, with a regression test.
- **Container network visibility** — cAdvisor targets now collect `container_network_receive_bytes_total` / `container_network_transmit_bytes_total` rates alongside CPU and memory.
- **Dead query helper** — removed an unused, incorrect `targets_for_service` repository method.
- **Source clarity** — alerts are labelled `Prometheus rule` (collector-generated) vs `Alertmanager` vs `Legacy simulator` vs `Manual`; infrastructure overview now reports the Prometheus interval and last collection time.

## Recommendations

1. **Collector reliability (short term)** — the collector runs inside the API process on an asyncio loop with synchronous SQLAlchemy calls. Extract it into a worker process or task queue (e.g. Dramatiq/Celery) with a distributed lock if more than one API replica is deployed, so collections run once per cluster and slow database writes do not block the event loop.
2. **Probe safety** — HTTP probes accept any URL, which allows SSRF against internal networks from a compromised admin account. Add an allowlist/denylist of host ranges, restrict schemes, and cap response body size (headers/timeout are already bounded and redirects are not followed).
3. **Alertmanager trust** — a single shared bearer token protects the webhook. For production, add TLS (mTLS or reverse-proxy auth) and restrict the webhook endpoint to the Alertmanager network; also add replay protection or dedupe timestamps if the endpoint is internet-reachable.
4. **Secrets management** — `JWT_SECRET`, database password and webhook token are supplied through environment/Compose secrets. Move them to your platform's secret manager (Vault, cloud secret manager) for production, and rotate the webhook token periodically.
5. **Data growth** — metric samples are pruned by age (`TELEMETRY_RETENTION_DAYS`) in application code. For larger fleets, downsample to 5-minute rollups before pruning, or query Prometheus range APIs directly and keep only derived status events in PostgreSQL.
6. **Alerting depth** — service-level checks evaluate on each collection; sustained-condition windows (e.g. degraded for N consecutive checks) are currently handled by Prometheus `for:` rules and target thresholds. Add per-target rule overrides and maintenance windows before wider rollout.
7. **Frontend performance** — pages load eagerly. Route-level code splitting (`React.lazy`) and memoising chart geometry become worthwhile once more views are added.
8. **Observability of SENTINEL itself** — expose `/metrics` (request latency, collector duration, collection errors) and structured JSON logs with correlation IDs; currently failures are visible in the UI and plain logs.
9. **Access control** — authentication exists but authorization is role-agnostic (`admin` role is stored but not enforced). Add route-level RBAC and an audit trail for edits/deletions of targets, services and incidents.
10. **Testing in CI** — unit/API tests (59 backend, 29 frontend) cover parsing, rules and UI helpers, while real Prometheus/Alertmanager validation was run manually. Add a Compose-based smoke test job to CI, and keep the proxy/collector regressions in automated tests.
11. **HA topology** — for production, run Prometheus with remote storage or redundant pairs and Alertmanager in a 3-node gossip cluster; the current single-node Compose stack is a development/demo topology.
