# Milestone 4 knowledge retrieval evaluation

Generated: 2026-12-24T17:39:50.047682+00:00  
Dataset: `sentinel-operations-v1` — 20 queries over 9 documents (43 chunks), top-5  
Embedding: `local-hash` / `hashing-ngrams-runtime-v1` (384 dims)  
Weights: lexical 0.45, semantic 0.25, keyword 0.3  
Chunking: 900 chars, 120 overlap

Run with:

```bash
cd backend
DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel' .venv/bin/python -m app.cli.evaluate_knowledge
```

## Hybrid retrieval vs single signals

| Mode | Recall@5 | MRR | nDCG@5 | Citation precision | Groundedness | Zero-result rate |
| --- | --- | --- | --- | --- | --- | --- |
| hybrid | 1.000 | 0.975 | 0.982 | 0.820 | 1.000 | 0.000 |
| lexical | 1.000 | 0.975 | 0.982 | 0.760 | 1.000 | 0.000 |
| semantic | 0.975 | 0.896 | 0.912 | 0.750 | 1.000 | 0.000 |
| keyword | 1.000 | 1.000 | 1.000 | 0.840 | 1.000 | 0.000 |

Definitions: Recall@k and nDCG@k are computed over the ranked, de-duplicated document list; citation precision is the share of returned top-k references whose document is labelled relevant; groundedness checks that every reference resolves to the indexed document version and chunk text; zero-result rate is the share of queries returning no reference.

## Latency (hybrid)

- Median: 12.0 ms
- p95: 29.0 ms
- Max: 40.0 ms

## Per-query results (hybrid)

| Query | Expected | First relevant rank | References returned | Latency (ms) |
| --- | --- | --- | --- | --- |
| order-service pods keep restarting with OOMKilled and heap growth | runbook-order-service-memory | 1 | runbook-order-service-memory, architecture-overview | 29 |
| payments API p99 latency high, database connection pool exhausted | runbook-payments-database-latency, vendor-postgres-pgbouncer | 1 | runbook-payments-database-latency, vendor-postgres-pgbouncer | 17 |
| users get 502 bad gateway from api-gateway, upstream connection refused | runbook-gateway-5xx | 1 | runbook-gateway-5xx, runbook-payments-database-latency | 20 |
| TLS handshake failures after certificate expiry | postmortem-cert-expiry | 1 | postmortem-cert-expiry | 16 |
| redis cache evictions causing database overload | postmortem-cache-outage | 1 | postmortem-cache-outage | 14 |
| how do I roll back a bad deployment safely | sop-release-rollback | 1 | sop-release-rollback, runbook-order-service-memory | 15 |
| kafka consumer lag keeps growing on order events | internal-note-kafka-consumer-lag | 1 | internal-note-kafka-consumer-lag, runbook-order-service-memory | 14 |
| where is telemetry collected and how are alerts routed | architecture-overview | 1 | architecture-overview, postmortem-cert-expiry | 12 |
| memory leak in the checkout worker | runbook-order-service-memory | 1 | runbook-order-service-memory | 9 |
| pgbouncer transaction pool mode settings for postgres | vendor-postgres-pgbouncer | 1 | vendor-postgres-pgbouncer, runbook-payments-database-latency | 11 |
| 5xx spike on the gateway after a deploy, should we disable a feature flag | runbook-gateway-5xx, sop-release-rollback | 1 | sop-release-rollback, runbook-gateway-5xx | 12 |
| slow postgres queries locking the payments table | runbook-payments-database-latency | 1 | runbook-payments-database-latency, postmortem-cache-outage, architecture-overview | 9 |
| cert-manager renewal failed and the certificate is not ready | postmortem-cert-expiry | 1 | postmortem-cert-expiry | 11 |
| replay dead letter queue messages for failed order events | internal-note-kafka-consumer-lag | 1 | internal-note-kafka-consumer-lag, runbook-order-service-memory | 11 |
| service dependencies and how correlated alerts become incidents | architecture-overview | 1 | architecture-overview, runbook-order-service-memory, runbook-gateway-5xx | 11 |
| checkout slow after catalog cache hit rate dropped | postmortem-cache-outage | 1 | postmortem-cache-outage, architecture-overview | 15 |
| containers getting killed because they run out of memory | runbook-order-service-memory | 1 | runbook-order-service-memory | 10 |
| clients see slow responses when the data store runs out of connections | runbook-payments-database-latency, vendor-postgres-pgbouncer | 1 | vendor-postgres-pgbouncer, runbook-payments-database-latency | 40 |
| server certificates no longer valid and handshakes fail | postmortem-cert-expiry | 1 | postmortem-cert-expiry, vendor-postgres-pgbouncer | 10 |
| backlog of messages waiting in the broker | internal-note-kafka-consumer-lag | 2 | runbook-payments-database-latency, internal-note-kafka-consumer-lag, vendor-postgres-pgbouncer, postmortem-cache-outage | 9 |

## Baseline regression check

No metric fell more than 0.03 below the stored baseline.
