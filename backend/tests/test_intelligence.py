"""Milestone 3 tests: normalization, detection, correlation, incident linking, RCA and AI fallback."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.config import Settings
from app.services.ai_investigator import (
    LLMError,
    OpenAICompatibleClient,
    extract_json_object,
    resolve_llm_config,
    validate_analysis,
    LLMUnavailable,
    LLMOutputInvalid,
)

API = "/api/v1"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def _points(values, spacing_seconds=60, end=NOW):
    count = len(values)
    return [
        (end - timedelta(seconds=spacing_seconds * (count - 1 - i)), float(value))
        for i, value in enumerate(values)
    ]


def _settings(**overrides):
    base = {
        "lookback_minutes": 120,
        "ewma_alpha": 0.3,
        "anomaly_sigma": 3.0,
        "min_baseline_samples": 8,
        "rate_of_change_pct_per_min": 25.0,
        "forecast_horizon_minutes": 30,
        "missing_telemetry_cycles": 3,
    }
    base.update(overrides)
    return base


# ---- pure detection algorithms ------------------------------------------------------


def test_robust_zscore_flags_outlier_and_respects_min_samples():
    from app.services.detection import robust_zscore

    assert robust_zscore([10.0, 11.0], 40.0, min_samples=8) is None
    result = robust_zscore([10.0, 11.0] * 6, 40.0, min_samples=8)
    assert result is not None
    assert result.median == 10.5
    assert result.z > 3.0
    calm = robust_zscore([30.0, 31.0] * 6, 31.5, min_samples=8)
    assert calm is not None and calm.z < 3.0


def test_threshold_breach_has_priority_and_confidence():
    from app.models.enums import AlertRule, DetectionKind
    from app.services.detection import DetectionSettings, detect_metric

    finding = detect_metric(
        "cpu_usage_percent",
        _points([30.0] * 10 + [92.0]),
        entity_label="node-1",
        thresholds={"cpu_threshold": 80.0},
        settings=DetectionSettings(**_settings()),
        now=NOW,
    )
    assert finding is not None
    assert finding.kind == DetectionKind.threshold
    assert finding.rule == AlertRule.high_cpu
    assert finding.severity.value == "high"
    assert finding.score >= 0.9
    assert finding.evidence["method"] == "static_threshold"
    assert finding.value == 92.0


def test_statistical_anomaly_flags_deviation_without_threshold_breach():
    from app.models.enums import DetectionKind
    from app.services.detection import DetectionSettings, detect_metric

    values = [30.0, 31.0] * 7 + [48.0]
    finding = detect_metric(
        "memory_usage_percent",
        _points(values),
        entity_label="node-1",
        thresholds={"memory_threshold": 85.0},
        settings=DetectionSettings(**_settings()),
        now=NOW,
    )
    assert finding is not None
    assert finding.kind == DetectionKind.statistical
    assert finding.evidence["method"] == "robust_zscore_ewma"
    assert finding.evidence["z_score"] >= 3.0
    assert finding.baseline == pytest.approx(30.5)


def test_rate_of_change_flags_rapid_rise():
    from app.models.enums import DetectionKind
    from app.services.detection import DetectionSettings, detect_metric

    values = [30.0, 36.0, 42.0, 48.0, 54.0, 60.0]
    points = _points(values, spacing_seconds=30)
    finding = detect_metric(
        "cpu_usage_percent",
        points,
        entity_label="node-1",
        thresholds={"cpu_threshold": 80.0},
        settings=DetectionSettings(**_settings()),
        now=NOW,
    )
    assert finding is not None
    assert finding.kind == DetectionKind.rate_of_change
    assert finding.evidence["method"] == "linear_regression_rate_of_change"
    assert finding.evidence["percent_per_minute"] > 25


def test_forecast_projects_threshold_exhaustion_and_respects_horizon():
    from app.models.enums import AlertRule, DetectionKind
    from app.services.detection import DetectionSettings, detect_metric

    values = [60.0, 61.0, 62.0, 63.0, 64.0, 65.0, 66.0]
    finding = detect_metric(
        "disk_usage_percent",
        _points(values),
        entity_label="node-1",
        thresholds={"disk_threshold": 80.0},
        settings=DetectionSettings(**_settings()),
        now=NOW,
    )
    assert finding is not None
    assert finding.kind == DetectionKind.forecast
    assert finding.rule == AlertRule.forecast
    assert 0 < finding.evidence["eta_minutes"] <= 30

    too_soon = detect_metric(
        "disk_usage_percent",
        _points(values),
        entity_label="node-1",
        thresholds={"disk_threshold": 80.0},
        settings=DetectionSettings(**_settings(forecast_horizon_minutes=5)),
        now=NOW,
    )
    assert too_soon is None


def test_flat_series_and_too_few_samples_do_not_fire():
    from app.services.detection import DetectionSettings, detect_metric

    settings = DetectionSettings(**_settings())
    calm = detect_metric(
        "cpu_usage_percent",
        _points([32.0] * 20),
        entity_label="node-1",
        thresholds={"cpu_threshold": 80.0},
        settings=settings,
        now=NOW,
    )
    assert calm is None
    short = detect_metric(
        "cpu_usage_percent",
        _points([30.0, 45.0]),
        entity_label="node-1",
        thresholds={"cpu_threshold": 80.0},
        settings=settings,
        now=NOW,
    )
    assert short is None


def test_missing_telemetry_detection_escalates_with_overdue_ratio():
    from app.models.enums import AlertRule, DetectionKind
    from app.services.detection import detect_missing_telemetry

    fresh = detect_missing_telemetry(
        entity_label="node-1",
        last_seen=NOW - timedelta(seconds=30),
        reference_time=None,
        now=NOW,
        interval_seconds=15,
        cycles=3,
    )
    assert fresh is None
    late = detect_missing_telemetry(
        entity_label="node-1",
        last_seen=NOW - timedelta(seconds=60),
        reference_time=None,
        now=NOW,
        interval_seconds=15,
        cycles=3,
    )
    assert late is not None
    assert late.kind == DetectionKind.missing_telemetry
    assert late.rule == AlertRule.missing_telemetry
    assert late.severity.value == "medium"
    very_late = detect_missing_telemetry(
        entity_label="node-1",
        last_seen=NOW - timedelta(seconds=200),
        reference_time=None,
        now=NOW,
        interval_seconds=15,
        cycles=3,
    )
    assert very_late is not None and very_late.severity.value == "high"
    assert very_late.evidence["missing_cycles"] == 13


# ---- normalization -------------------------------------------------------------------


def test_alert_normalizer_dedups_escalates_and_preserves_source_payload(db):
    from app.models.alert import Alert
    from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
    from app.services.alert_normalize import AlertNormalizer, AlertSignal

    normalizer = AlertNormalizer(db)
    first = AlertSignal(
        source=AlertSource.alertmanager,
        rule=AlertRule.host_down,
        title="Host down",
        description="first",
        severity=AlertSeverity.medium,
        fingerprint="alert:same",
        group_key="alertmanager|node|host_down",
        source_payload={"original": {"status": "firing"}},
        evidence={"labels": {"instance": "host-1"}},
        occurred_at=NOW,
    )
    alert, created = normalizer.record(first)
    assert created is True
    assert alert.occurrences == 1

    second = AlertSignal(
        source=AlertSource.alertmanager,
        rule=AlertRule.host_down,
        title="Host down",
        description="still firing",
        severity=AlertSeverity.critical,
        fingerprint="alert:same",
        group_key="alertmanager|node|host_down",
        source_payload={"original": {"status": "firing", "value": "1"}},
        occurred_at=NOW + timedelta(minutes=1),
    )
    updated, created_again = normalizer.record(second)
    assert created_again is False
    assert updated.id == alert.id
    assert updated.occurrences == 2
    assert updated.severity == AlertSeverity.critical
    assert updated.description == "still firing"
    assert updated.source_payload["original"]["value"] == "1"
    assert db.query(Alert).filter(Alert.fingerprint == "alert:same").count() == 1

    resolved = normalizer.resolve_by_fingerprint("alert:same", "cleared", now=NOW + timedelta(minutes=2))
    assert resolved is not None and resolved.status == AlertStatus.resolved
    third, created_third = normalizer.record(second)
    assert created_third is True
    assert third.id != alert.id


# ---- correlation ---------------------------------------------------------------------


def _node(alert_id, *, service_id=None, target_id=None, rule="high_cpu", severity="high", at=None, metric=None):
    from app.services.correlation import AlertNode

    at = at or NOW
    return AlertNode(
        id=alert_id,
        title=f"alert {alert_id}",
        rule=rule,
        severity=severity,
        service_id=service_id,
        target_id=target_id,
        instance=None,
        job=None,
        metric=metric,
        first_seen=at,
        last_seen=at,
    )


def test_time_proximity_alone_never_correlates():
    from app.services.correlation import Topology, group_alerts, score_pair

    left = _node("a", service_id="svc-a", target_id="t-a", rule="high_cpu")
    right = _node("b", service_id="svc-b", target_id="t-b", rule="manual", metric="other")
    result = score_pair(left, right, topology=Topology(), window_minutes=30, now=NOW)
    assert result.structural is False
    assert result.eligible is False
    assert [factor.name for factor in result.factors] == ["time_proximity"]
    assert result.score <= 0.2
    assert "not enough" in result.summary

    groups = group_alerts([left, right], topology=Topology(), window_minutes=30, min_score=0.5, now=NOW)
    assert len(groups) == 2


def test_shared_service_and_target_correlate_with_explained_factors():
    from app.services.correlation import Topology, group_alerts, score_pair

    left = _node("a", service_id="svc-a", target_id="t-a", rule="high_cpu")
    right = _node("b", service_id="svc-a", target_id="t-a", rule="high_memory")
    result = score_pair(left, right, topology=Topology(service_names={"svc-a": "Checkout"}), window_minutes=30, now=NOW)
    assert result.eligible is True
    assert result.score >= 0.5
    names = {factor.name for factor in result.factors}
    assert {"time_proximity", "topology", "shared_resource"} <= names
    assert "same telemetry target" in result.summary

    groups = group_alerts(
        [left, right], topology=Topology(service_names={"svc-a": "Checkout"}), window_minutes=30, min_score=0.5, now=NOW
    )
    assert len(groups) == 1
    assert len(groups[0].alerts) == 2
    assert groups[0].confidence >= 0.5
    assert groups[0].edges[0]["correlation"]["factors"]


def test_dependency_topology_correlates_inside_window_only():
    from app.services.correlation import Topology, score_pair

    topology = Topology(service_names={"svc-api": "API", "svc-db": "Database"})
    topology.add_edge("svc-api", "svc-db", "API")
    api = _node("api", service_id="svc-api", target_id="t-api", rule="service_degraded", at=NOW)
    db = _node("db", service_id="svc-db", target_id="t-db", rule="high_cpu", at=NOW)
    result = score_pair(api, db, topology=topology, window_minutes=30, now=NOW)
    assert result.eligible is True
    assert any("depends on" in factor.detail for factor in result.factors)
    assert result.score >= 0.5

    old = _node("old", service_id="svc-db", target_id="t-db", rule="high_cpu", at=NOW - timedelta(hours=3))
    too_far = score_pair(api, old, topology=topology, window_minutes=30, now=NOW)
    assert too_far.eligible is False
    assert "outside" not in too_far.summary.lower()


def test_history_signal_adds_evidence_for_recurring_pairs():
    from app.services.correlation import CorrelationHistory, Topology, score_pair

    history = CorrelationHistory()
    history.add({"svc-a", "svc-b"}, set())
    left = _node("a", service_id="svc-a", target_id="t-a", rule="manual")
    right = _node("b", service_id="svc-b", target_id="t-b", rule="manual")
    with_history = score_pair(left, right, topology=Topology(), history=history, window_minutes=30, now=NOW)
    without = score_pair(left, right, topology=Topology(), window_minutes=30, now=NOW)
    assert with_history.score > without.score
    assert any(factor.name == "history" for factor in with_history.factors)


# ---- API integration -----------------------------------------------------------------


def _seed_target(db, name, *, metrics, last_collected_at=None, now=None, kind="host"):
    from app.models.enums import ServiceStatus, TargetKind, TargetStatus
    from app.models.monitoring import TelemetrySample, TelemetryTarget

    target = TelemetryTarget(
        name=name,
        kind=TargetKind(kind),
        environment="production",
        owner="Tests",
        job="node",
        instance=f"127.0.0.1:91{len(name)}",
        enabled=True,
        status=TargetStatus.healthy,
        last_collected_at=last_collected_at or now,
    )
    db.add(target)
    db.flush()
    for metric, values in metrics.items():
        for collected_at, value in values:
            db.add(
                TelemetrySample(
                    target_id=target.id,
                    metric=metric,
                    value=value,
                    collected_at=collected_at,
                )
            )
    db.flush()
    return target


def _seed_service(db, name, target_id, **overrides):
    from app.models.enums import (
        MonitoringSource,
        ServiceEnvironment,
        ServiceStatus,
        ServiceTier,
        SimulationProfile,
    )
    from app.models.service import Service

    service = Service(
        name=name,
        description="Seeded by test",
        environment=overrides.get("environment", ServiceEnvironment.production),
        tier=overrides.get("tier", ServiceTier.critical),
        owner="Tests",
        monitoring_enabled=True,
        monitoring_source=MonitoringSource.prometheus,
        telemetry_target_id=target_id,
        simulation_profile=SimulationProfile.stable,
        status=ServiceStatus.healthy,
    )
    db.add(service)
    db.flush()
    return service


def test_detection_run_creates_normalized_alert_incident_and_intelligence(
    client, auth, db, monkeypatch
):
    from app.core import config as config_module
    from app.models.enums import DetectionEventStatus, DetectionKind
    from app.services.detection import DetectionEngine

    now = datetime.now(timezone.utc)
    values = _points([30.0] * 12 + [96.0], spacing_seconds=15, end=now)
    target = _seed_target(db, "det-node-01", metrics={"cpu_usage_percent": values}, now=now)
    service = _seed_service(db, "det-service-01", target.id)
    db.commit()

    summary = DetectionEngine(db, config_module.get_settings()).run(now=now)
    assert summary.created == 1
    assert summary.alerts_created == 1
    assert summary.findings == 1

    events = client.get(f"{API}/intelligence/detection-events", headers=auth).json()
    assert events["total"] == 1
    event = events["items"][0]
    assert event["kind"] == DetectionKind.threshold.value
    assert event["status"] == DetectionEventStatus.active.value
    assert event["service_name"] == "det-service-01"
    assert event["target_name"] == "det-node-01"
    assert event["evidence"]["method"] == "static_threshold"
    assert event["alert_id"] is not None

    alerts = client.get(f"{API}/alerts", headers=auth).json()
    assert alerts["total"] == 1
    alert = alerts["items"][0]
    assert alert["fingerprint"].startswith("alert:")
    assert alert["detection_kind"] == "threshold"
    assert alert["confidence"] and alert["confidence"] >= 0.9
    assert alert["last_value"] == 96.0

    incidents = client.get(f"{API}/incidents", headers=auth).json()
    assert incidents["total"] == 1
    incident = incidents["items"][0]
    assert incident["confidence"] is not None

    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert len(detail["linked_alerts"]) == 1
    assert detail["linked_alerts"][0]["role"] == "primary"

    intelligence = client.get(f"{API}/incidents/{incident['id']}/intelligence", headers=auth).json()
    assert intelligence["correlation"]["alert_count"] == 1
    assert intelligence["root_causes"]
    top = intelligence["root_causes"][0]
    assert top["category"] == "resource_exhaustion"
    assert top["supporting_evidence"]
    assert all(item["type"] in {"alert", "detection", "metric", "check", "topology", "history"} for item in intelligence["evidence"])
    assert any("change or deployment feed" in item for item in intelligence["missing_information"])
    assert intelligence["affected_services"] == ["det-service-01"]

    # A repeated detection run updates the same alert and does not create a second incident.
    second = DetectionEngine(db, config_module.get_settings()).run(now=now + timedelta(seconds=20))
    assert second.updated == 1
    assert second.created == 0
    alerts_after = client.get(f"{API}/alerts", headers=auth).json()
    assert alerts_after["total"] == 1
    assert alerts_after["items"][0]["occurrences"] == 2
    assert client.get(f"{API}/incidents", headers=auth).json()["total"] == 1

    # Condition clears: active detection event and its alert are auto-resolved.
    healthy = _points([30.0] * 14, spacing_seconds=15, end=now + timedelta(seconds=20))
    from app.models.monitoring import TelemetrySample, TelemetryTarget

    db.add_all(
        [
            TelemetrySample(
                target_id=target.id, metric="cpu_usage_percent", value=value, collected_at=collected_at
            )
            for collected_at, value in healthy
        ]
    )
    db_target = db.get(TelemetryTarget, target.id)
    db_target.last_collected_at = now + timedelta(seconds=20)
    db.commit()
    cleared = DetectionEngine(db, config_module.get_settings()).run(now=now + timedelta(seconds=20))
    assert cleared.resolved == 1
    assert cleared.alerts_resolved == 1
    events_after = client.get(
        f"{API}/intelligence/detection-events", params={"status": "resolved"}, headers=auth
    ).json()
    assert events_after["total"] == 1
    alert_after = client.get(f"{API}/alerts/{alert['id']}", headers=auth).json()
    assert alert_after["status"] == "resolved"
    assert "condition cleared" in alert_after["resolution_note"]


def test_correlated_critical_alerts_join_one_incident(client, auth, db):
    from app.core import config as config_module
    from app.models.intelligence import ServiceDependency
    from app.services.detection import DetectionEngine

    now = datetime.now(timezone.utc)
    cpu = _points([35.0] * 12 + [97.0], spacing_seconds=15, end=now)
    memory = _points([45.0] * 12 + [96.0], spacing_seconds=15, end=now)
    target_a = _seed_target(db, "corr-node-a", metrics={"cpu_usage_percent": cpu}, now=now)
    target_b = _seed_target(db, "corr-node-b", metrics={"memory_usage_percent": memory}, now=now)
    service_a = _seed_service(db, "corr-api", target_a.id)
    service_b = _seed_service(db, "corr-db", target_b.id, tier="standard")
    db.add(
        ServiceDependency(
            service_id=service_a.id,
            depends_on_service_id=service_b.id,
            description="API reads from the database",
        )
    )
    db.commit()

    summary = DetectionEngine(db, config_module.get_settings()).run(now=now)
    assert summary.created == 2
    assert summary.alerts_created == 2

    incidents = client.get(f"{API}/incidents", headers=auth).json()
    assert incidents["total"] == 1
    incident_id = incidents["items"][0]["id"]

    detail = client.get(f"{API}/incidents/{incident_id}", headers=auth).json()
    roles = sorted(link["role"] for link in detail["linked_alerts"])
    assert roles == ["correlated", "primary"]
    assert detail["confidence"] is not None and detail["confidence"] >= 0.5

    intelligence = client.get(f"{API}/incidents/{incident_id}/intelligence", headers=auth).json()
    assert intelligence["correlation"]["alert_count"] == 2
    correlated = [item for item in intelligence["correlation"]["alerts"] if item["role"] == "correlated"]
    assert correlated and correlated[0]["correlation_score"] >= 0.5
    reasons = {reason.get("name") for reason in correlated[0]["correlation_reasons"]}
    assert "topology" in reasons
    assert any("depends on" in edge["correlation"]["summary"] for edge in intelligence["correlation"]["edges"])
    categories = [candidate["category"] for candidate in intelligence["root_causes"]]
    assert "resource_exhaustion" in categories

    events = client.get(f"{API}/incidents/{incident_id}", headers=auth).json()["events"]
    assert any(event["event_type"] == "alert_correlated" for event in events)

    # Existing open incident is reused on a later correlated alert.
    extra = _points([20.0] * 12 + [90.0], spacing_seconds=15, end=now)
    target_c = _seed_target(db, "corr-node-c", metrics={"cpu_usage_percent": extra}, now=now)
    service_c = _seed_service(db, "corr-worker", target_c.id)
    db.add(ServiceDependency(service_id=service_c.id, depends_on_service_id=service_b.id))
    db.commit()
    DetectionEngine(db, config_module.get_settings()).run(now=now)
    assert client.get(f"{API}/incidents", headers=auth).json()["total"] == 1

    groups = client.get(f"{API}/intelligence/alert-groups", headers=auth).json()
    assert groups and any(len(group["alert_ids"]) >= 2 for group in groups)
    grouped = next(group for group in groups if len(group["alert_ids"]) >= 2)
    assert grouped["confidence"] >= 0.5
    assert grouped["edges"][0]["correlation"]["factors"]


# ---- investigation pipeline ----------------------------------------------------------


def _make_alert_incident(db, *, severity="critical", rule="service_down"):
    from app.models.alert import Alert
    from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
    from app.services.incident_intelligence import IncidentIntelligence

    now = datetime.now(timezone.utc)
    alert = Alert(
        service_id=None,
        title="Database is down",
        description="Connection refused",
        severity=AlertSeverity(severity),
        status=AlertStatus.open,
        source=AlertSource.manual,
        rule=AlertRule(rule),
        first_seen_at=now,
        last_seen_at=now,
        fingerprint=f"alert:test:{uuid.uuid4()}",
        occurrences=1,
        evidence={"labels": {"instance": "db-1"}},
    )
    db.add(alert)
    db.flush()
    incident = IncidentIntelligence(db).on_alert(alert, created=True)
    db.commit()
    assert incident is not None
    return incident


def test_investigation_endpoints_are_idempotent_reports(client, auth, db):
    incident = _make_alert_incident(db)
    intelligence = client.get(f"{API}/incidents/{incident.id}/intelligence", headers=auth).json()
    top = intelligence["root_causes"][0]
    assert top["category"] == "availability_failure"
    assert top["supporting_evidence"][0]["id"] == "ev-alert-1"

    response = client.post(f"{API}/incidents/{incident.id}/investigate", headers=auth)
    assert response.status_code == 200
    report = response.json()
    assert report["provider"] == "deterministic"
    assert report["status"] == "completed"
    assert report["llm_used"] is False
    assert report["likely_root_cause"]
    assert report["hypotheses"][0]["supporting_evidence_ids"] == ["ev-alert-1"]
    assert report["recommendations"]
    assert any("AI provider" in limitation for limitation in report["limitations"])
    assert report["evidence"]

    second = client.post(f"{API}/incidents/{incident.id}/investigate", headers=auth)
    assert second.status_code == 200
    assert second.json()["id"] != report["id"]
    history = client.get(f"{API}/incidents/{incident.id}/investigations", headers=auth).json()
    assert len(history) == 2

    detail = client.get(f"{API}/incidents/{incident.id}", headers=auth).json()
    assert detail["investigation_status"] == "completed"
    types = [event["event_type"] for event in detail["events"]]
    assert "investigation_completed" in types
    assert "root_cause_suggested" in types


class FakeLLM:
    provider = "openai"
    model = "fake-model"

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload if isinstance(self.payload, str) else json.dumps(self.payload)


def _ai_settings(**overrides):
    values = {"ai_provider": "openai", "ai_api_key": "test-key", "ai_model": "fake-model"}
    values.update(overrides)
    return Settings(**values)


def test_ai_investigator_accepts_grounded_output_and_stores_it(db):
    from app.services.ai_investigator import AIInvestigator

    incident = _make_alert_incident(db)
    payload = {
        "summary": "The database is unreachable, which removed the service from availability.",
        "likely_root_cause": "Database host is unreachable (connection refused).",
        "hypotheses": [
            {
                "statement": "Database host is down and refusing connections.",
                "confidence": 0.82,
                "supporting_evidence_ids": ["ev-alert-1"],
                "contradicting_evidence_ids": [],
            }
        ],
        "recommended_actions": [
            {"action": "Restart the database host and verify connectivity.", "rationale": "Cited availability alert.", "risk": "medium"}
        ],
        "missing_information": ["Logs are not collected."],
        "uncertainty_notes": ["Only one alert was linked."],
    }
    fake = FakeLLM(payload)
    report = AIInvestigator(db, settings=_ai_settings(), llm_client=fake).investigate(incident.id)
    assert fake.calls, "LLM should have been called"
    assert "ev-alert-1" in fake.calls[0][1]
    assert report.provider == "openai"
    assert report.model == "fake-model"
    assert report.llm_used is True
    assert report.status.value == "completed"
    assert report.likely_root_cause.startswith("Database host")
    assert report.confidence == pytest.approx(0.82)
    assert report.hypotheses[0]["supporting_evidence_ids"] == ["ev-alert-1"]
    assert report.raw_response == payload
    assert any("Only one alert" in limitation for limitation in report.limitations)
    assert incident.investigation_status.value == "completed"


@pytest.mark.parametrize(
    "payload, expected_fragment",
    [
        (
            {
                "summary": "The database is unreachable, which removed the service from availability.",
                "likely_root_cause": "Invented cause",
                "hypotheses": [
                    {
                        "statement": "A hypothesis citing evidence that was never supplied.",
                        "confidence": 0.9,
                        "supporting_evidence_ids": ["ev-alert-999"],
                    }
                ],
            },
            "not provided",
        ),
        ("not json at all", "JSON"),
        (
            {"summary": "short", "likely_root_cause": "x", "hypotheses": []},
            "schema validation",
        ),
        (
            {
                "summary": "A plausible summary but the hypothesis has no supporting ids.",
                "likely_root_cause": "Something",
                "hypotheses": [{"statement": "Unsupported hypothesis statement.", "confidence": 0.7}],
            },
            "supported by a provided evidence id",
        ),
        (LLMError("AI request timed out after 20s"), "timed out"),
    ],
)
def test_ai_investigator_falls_back_safely(db, payload, expected_fragment):
    from app.services.ai_investigator import AIInvestigator

    incident = _make_alert_incident(db)
    fake = FakeLLM(payload)
    report = AIInvestigator(db, settings=_ai_settings(), llm_client=fake).investigate(incident.id)
    assert report.llm_used is False
    assert report.provider == "deterministic"
    assert report.status.value == "fallback_completed"
    assert report.likely_root_cause == "Database is down or unreachable" or report.likely_root_cause
    assert report.hypotheses and report.hypotheses[0]["supporting_evidence_ids"] == ["ev-alert-1"]
    joined = " ".join(report.limitations)
    assert expected_fragment.lower() in joined.lower()
    assert report.raw_response is None or isinstance(report.raw_response, dict)
    assert incident.investigation_status.value == "fallback_completed"


def test_validate_analysis_rejects_unknown_ids_directly():
    allowed = {"ev-alert-1"}
    good = {
        "summary": "A sufficiently long summary of the incident.",
        "likely_root_cause": "Host is down",
        "hypotheses": [
            {"statement": "Host is down.", "confidence": 0.6, "supporting_evidence_ids": ["ev-alert-1"]}
        ],
    }
    parsed = validate_analysis(good, allowed)
    assert parsed.hypotheses[0].confidence == 0.6
    bad = json.loads(json.dumps(good))
    bad["hypotheses"][0]["supporting_evidence_ids"] = ["ev-alert-2"]
    with pytest.raises(LLMOutputInvalid):
        validate_analysis(bad, allowed)
    assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(LLMOutputInvalid):
        extract_json_object("plain text")


def test_llm_provider_config_validation():
    with pytest.raises(LLMUnavailable):
        resolve_llm_config(Settings(ai_provider="none"))
    with pytest.raises(LLMUnavailable):
        resolve_llm_config(Settings(ai_provider="openai", ai_api_key=None, ai_model="m"))
    with pytest.raises(LLMUnavailable):
        resolve_llm_config(Settings(ai_provider="openai", ai_api_key="k", ai_model=None))
    config = resolve_llm_config(Settings(ai_provider="openai", ai_api_key="k", ai_model="m"))
    assert config.base_url == "https://api.openai.com/v1"
    anthropic = resolve_llm_config(Settings(ai_provider="anthropic", ai_api_key="k", ai_model="claude"))
    assert anthropic.base_url == "https://api.anthropic.com"


def test_openai_client_success_and_timeout_with_mock_transport():
    from app.services.ai_investigator import LLMConfig

    config = LLMConfig(
        provider="openai",
        model="fake-model",
        api_key="test-key",
        base_url="https://api.example.test/v1",
        timeout=2.0,
    )

    def success(request):
        body = json.loads(request.content)
        assert body["model"] == "fake-model"
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(200, json={"choices": [{"message": {"content": "{\"ok\": true}"}}]})

    client = OpenAICompatibleClient(config, transport=httpx.MockTransport(success))
    assert client.complete("system", "user") == '{"ok": true}'

    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    slow = OpenAICompatibleClient(config, transport=httpx.MockTransport(timeout))
    with pytest.raises(LLMError, match="timed out"):
        slow.complete("system", "user")

    def rejected(request):
        return httpx.Response(500, json={"error": "boom"})

    failing = OpenAICompatibleClient(config, transport=httpx.MockTransport(rejected))
    with pytest.raises(LLMError, match="HTTP 500"):
        failing.complete("system", "user")


# ---- configuration, dependencies, topology -----------------------------------------


def test_dependency_and_detection_config_endpoints(client, auth):
    from tests.conftest import create_service

    api = create_service(client, auth, name="topo-api")
    db_service = create_service(client, auth, name="topo-db")

    self_edge = client.post(
        f"{API}/services/{api['id']}/dependencies",
        json={"depends_on_service_id": api["id"]},
        headers=auth,
    )
    assert self_edge.status_code == 400

    created = client.post(
        f"{API}/services/{api['id']}/dependencies",
        json={"depends_on_service_id": db_service["id"], "description": "reads from"},
        headers=auth,
    )
    assert created.status_code == 201, created.text
    edge = created.json()
    assert edge["service_name"] == "topo-api"
    assert edge["depends_on_name"] == "topo-db"

    duplicate = client.post(
        f"{API}/services/{api['id']}/dependencies",
        json={"depends_on_service_id": db_service["id"]},
        headers=auth,
    )
    assert duplicate.status_code == 409

    listed = client.get(f"{API}/services/{api['id']}/dependencies", headers=auth).json()
    assert len(listed) == 1

    topo = client.get(f"{API}/intelligence/topology", headers=auth).json()
    assert {node["name"] for node in topo["nodes"]} >= {"topo-api", "topo-db"}
    assert any(edge["service_id"] == api["id"] for edge in topo["edges"])

    config_default = client.get(f"{API}/services/{api['id']}/detection-config", headers=auth).json()
    assert config_default["effective"]["anomaly_sigma"] == 3.0
    assert config_default["overrides"]["cpu_threshold"] is None

    updated = client.put(
        f"{API}/services/{api['id']}/detection-config",
        json={"cpu_threshold": 70, "anomaly_sigma": 2.5, "correlation_min_score": 0.6},
        headers=auth,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["effective"]["cpu_threshold"] == 70.0
    assert body["effective"]["anomaly_sigma"] == 2.5
    assert body["effective"]["correlation_min_score"] == 0.6
    assert body["overrides"]["cpu_threshold"] == 70.0

    invalid = client.put(
        f"{API}/services/{api['id']}/detection-config",
        json={"anomaly_sigma": 0.5},
        headers=auth,
    )
    assert invalid.status_code == 422
    empty = client.put(f"{API}/services/{api['id']}/detection-config", json={}, headers=auth)
    assert empty.status_code == 422

    removed = client.delete(
        f"{API}/services/{api['id']}/dependencies/{edge['id']}", headers=auth
    )
    assert removed.status_code == 204
    assert client.get(f"{API}/services/{api['id']}/dependencies", headers=auth).json() == []

    run = client.post(f"{API}/intelligence/detection/run", headers=auth)
    assert run.status_code == 200
    assert run.json()["enabled"] is True
    events = client.get(f"{API}/intelligence/detection-events", headers=auth).json()
    assert events["total"] == 0


def test_manual_critical_alert_creates_incident_and_repeats_are_deduplicated(client, auth):
    from tests.conftest import create_service

    service = create_service(client, auth, name="manual-svc")
    first = client.post(
        f"{API}/alerts",
        json={
            "service_id": service["id"],
            "title": "Manual outage report",
            "description": "Operator saw 503s",
            "severity": "critical",
        },
        headers=auth,
    )
    assert first.status_code == 201, first.text
    alert = first.json()
    assert alert["source"] == "manual"

    second = client.post(
        f"{API}/alerts",
        json={
            "service_id": service["id"],
            "title": "Manual outage report",
            "description": "Still seeing 503s",
            "severity": "critical",
        },
        headers=auth,
    )
    assert second.status_code == 201
    assert second.json()["id"] == alert["id"]
    assert second.json()["occurrences"] == 2

    incidents = client.get(f"{API}/incidents", headers=auth).json()
    assert incidents["total"] == 1
    assert incidents["items"][0]["confidence"] is not None
