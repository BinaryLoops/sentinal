from __future__ import annotations

import math
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import hash_password
from app.models.enums import ServiceEnvironment, TargetKind, TargetStatus
from app.models.monitoring import TelemetrySample, TelemetryTarget
from app.models.user import User
from app.predictive import engine, feedback, registry, statistics
from app.predictive.anomaly import assess_series_anomaly
from app.predictive.baseline import build_behavior_profile, profile_deviation_zscore
from app.predictive.evaluation import classify_psi, run_full_evaluation
from app.predictive.forecast import RISK_SPECS, RiskSpec, assess_risk, capacity_forecast
from app.predictive.registry import ConflictError

API = "/api/v1"


# ---------------------------------------------------------------------- pure math
def test_forecast_interval_and_confidence():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    points = [(base + timedelta(hours=i), 50.0 + 0.2 * i) for i in range(48)]
    result = statistics.forecast(points, horizon_minutes=24 * 60, step_minutes=60)
    assert result.points
    last = result.points[-1]
    assert last.lower <= last.value <= last.upper
    assert 0.05 <= result.confidence <= 0.95
    # Linear trend extrapolation should be close to the true continuation.
    assert abs(last.value - (50.0 + 0.2 * 71)) < 3.0


def test_forecast_does_not_raise_on_flat_series():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    points = [(base + timedelta(hours=i), 10.0) for i in range(24)]
    result = statistics.forecast(points, horizon_minutes=6 * 60, step_minutes=60)
    assert result.points[-1].upper >= result.points[-1].lower


def test_change_point_and_psi():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    points = [(base + timedelta(hours=i), 10.0 + (i % 2) * 0.1) for i in range(24)]
    points += [(base + timedelta(hours=24 + i), 25.0 + (i % 2) * 0.1) for i in range(24)]
    changes = statistics.detect_change_points(points)
    assert changes, "expected a change point at the level shift"
    assert abs((changes[0].at - (base + timedelta(hours=24))).total_seconds()) <= 3 * 3600
    baseline = [10 + (i % 3) * 0.1 for i in range(200)]
    same = statistics.psi(baseline, [10 + (i % 3) * 0.1 for i in range(200)])
    shifted = statistics.psi(baseline, [25 + (i % 3) * 0.1 for i in range(200)])
    assert same < 0.1
    assert shifted > 0.25


def test_behavior_profile_and_deviation():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    points = [
        (base + timedelta(hours=i), 20.0 + 5.0 * math.sin(2 * math.pi * (i % 24) / 24) + (i % 5) * 0.1)
        for i in range(24 * 14)
    ]
    profile = build_behavior_profile(points)
    assert profile["sample_count"] == len(points)
    assert len(profile["hourly"]) == 24
    assert profile["state"] in {"normal", "elevated", "depressed"}
    score = profile_deviation_zscore(profile, 90.0, points[-1][0])
    assert score > 3.0


def test_anomaly_suppression_and_sustained_detection():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    normal = [(base + timedelta(hours=i), 10.0 + 0.05 * math.sin(i)) for i in range(24 * 10)]
    profile = build_behavior_profile(normal)

    spike_only = normal + [(base + timedelta(hours=240 + k), 10.0) for k in range(5)]
    spike_only.append((base + timedelta(hours=245), 80.0))
    verdict = assess_series_anomaly("cpu_usage_percent", spike_only, profile)
    assert verdict["verdict"] != "anomalous"
    assert verdict["suppressed"] is True

    sustained = normal + [(base + timedelta(hours=240 + k), 80.0) for k in range(4)]
    verdict = assess_series_anomaly("cpu_usage_percent", sustained, profile)
    assert verdict["verdict"] == "anomalous"
    assert verdict["suppressed"] is False
    assert verdict["severity"] in {"medium", "high", "critical"}


def test_risk_assessment_and_capacity_eta():
    spec = next(s for s in RISK_SPECS if s.risk_type == "cpu_saturation")
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rising = [(base + timedelta(hours=i), 40.0 + 0.5 * i) for i in range(72)]
    profile = build_behavior_profile(rising)
    finding = assess_risk(spec, rising, profile=profile, now=base + timedelta(hours=71))
    assert finding is not None
    assert finding.advisory is True
    assert finding.creates_incident is False
    assert 0.0 <= finding.probability <= 1.0
    assert finding.evidence["horizon_probabilities"]
    assert finding.lower_bound is not None and finding.upper_bound is not None
    assert finding.lower_bound <= finding.upper_bound
    capacity = capacity_forecast(spec, rising, profile=profile, horizon_hours=168)
    assert capacity["eta_minutes"] is not None
    assert capacity["advisory"] is True


def test_healthy_series_has_low_risk():
    spec = next(s for s in RISK_SPECS if s.risk_type == "cpu_saturation")
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    flat = [(base + timedelta(hours=i), 20.0 + (i % 2) * 0.2) for i in range(72)]
    profile = build_behavior_profile(flat)
    finding = assess_risk(spec, flat, profile=profile, now=base + timedelta(hours=71), min_probability=0.4)
    assert finding is None or finding.probability < 0.5


def test_evaluation_harness_is_deterministic_and_passes_gate():
    first = run_full_evaluation(seed=42)
    second = run_full_evaluation(seed=42)
    assert first["passed_gate"] is True
    assert first["metrics"] == second["metrics"]
    metrics = first["metrics"]
    assert metrics["precision"] >= 0.70 and metrics["recall"] >= 0.70
    assert metrics["false_positive_rate"] <= 0.20
    assert metrics["interval_coverage"] >= 0.50
    assert metrics["brier_score"] <= 0.25
    assert metrics["anomaly_recall"] >= 0.70
    assert "baseline_metrics" in first and first["baseline_metrics"]
    assert classify_psi(0.05) == "stable" and classify_psi(0.15) == "watch" and classify_psi(0.4) == "drift"


# ---------------------------------------------------------------------- DB helpers
def _user(db, email: str, role: str) -> User:
    user = User(
        email=email,
        full_name=f"Test {role.title()}",
        hashed_password=hash_password("TestPass123!"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str) -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "TestPass123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _target_with_rising_cpu(db) -> TelemetryTarget:
    target = TelemetryTarget(
        name="node-predict-01",
        kind=TargetKind.host,
        environment=ServiceEnvironment.production,
        description="Predictive test target",
        owner="Test Team",
        job="node",
        instance="127.0.0.1:9100",
        enabled=True,
        status=TargetStatus.healthy,
    )
    db.add(target)
    db.flush()
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    samples = []
    for i in range(14 * 24 * 4):
        at = now - timedelta(hours=14 * 24) + timedelta(minutes=15 * i)
        progress = i / (14 * 24 * 4 - 1)
        samples.append(
            TelemetrySample(target_id=target.id, metric="cpu_usage_percent", value=30.0 + 55.0 * progress, collected_at=at)
        )
        samples.append(
            TelemetrySample(target_id=target.id, metric="memory_usage_percent", value=45.0 + (i % 8) * 0.1, collected_at=at)
        )
    db.add_all(samples)
    db.commit()
    db.refresh(target)
    return target


# ---------------------------------------------------------------------- registry lifecycle
def test_registry_lifecycle_gate_promote_rollback(db):
    admin = _user(db, "registry-admin@sentinel.local", "admin")
    model = registry.ensure_model(db)
    db.commit()
    initial = registry.active_version(model)
    assert initial is not None
    assert initial.version == "m11-deterministic-v1"

    candidate = registry.register_candidate(db, name=model.name, version="m11-candidate-v2", notes="test candidate", actor=admin)
    assert candidate.status == "candidate"
    with pytest.raises(ConflictError):
        registry.promote_version(db, name=model.name, version="m11-candidate-v2", actor=admin)

    result = run_full_evaluation(seed=42)
    record = registry.record_evaluation(db, result=result, name=model.name, version="m11-candidate-v2", actor=admin)
    assert record.passed_gate is True
    promoted = registry.promote_version(db, name=model.name, version="m11-candidate-v2", actor=admin)
    assert promoted.status == "active"
    db.refresh(model)
    assert registry.active_version(model).version == "m11-candidate-v2"

    rolled_back = registry.rollback_version(db, name=model.name, actor=admin)
    assert rolled_back.version == "m11-deterministic-v1"
    db.refresh(model)
    assert registry.active_version(model).version == "m11-deterministic-v1"
    events = [e.event_type for e in registry.model_events(db, model.id)]
    assert "promoted" in events and "rolled_back" in events


def test_feedback_updates_risk_status(db):
    admin = _user(db, "feedback-admin@sentinel.local", "admin")
    _target_with_rising_cpu(db)
    engine.run_analysis(db, lookback_days=14, actor=admin)
    risks = engine.list_risks(db, status="open", limit=5)
    assert risks, "expected an open risk from synthetic telemetry"
    risk = risks[0]
    entry = feedback.submit_feedback(
        db, actor=admin, subject_type="risk", label="confirmed", subject_id=str(risk.id), risk_id=risk.id, note="seen in lab"
    )
    assert entry.label == "confirmed"
    db.refresh(risk)
    assert risk.status == "confirmed"
    summary = feedback.feedback_summary(db)
    assert summary["risk_labels"]["confirmed"] >= 1
    with pytest.raises(Exception):
        feedback.submit_feedback(db, actor=admin, subject_type="risk", label="not-a-label", subject_id=str(risk.id))


# ---------------------------------------------------------------------- engine + API
def test_analysis_is_advisory_and_never_creates_incidents(client, auth, db):
    _target_with_rising_cpu(db)
    before = client.get(f"{API}/incidents", headers=auth).json()["total"]
    response = client.post(f"{API}/predictive/analyze", json={"lookback_days": 14}, headers=auth)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["incidents_created"] == 0
    assert summary["advisory"] is True
    assert summary["targets_analyzed"] >= 1
    assert summary["risks_open"] >= 1
    after = client.get(f"{API}/incidents", headers=auth).json()["total"]
    assert after == before


def test_predictive_endpoints_and_rbac(client, auth, db):
    _target_with_rising_cpu(db)
    _user(db, "viewer-predict@sentinel.local", "viewer")
    _user(db, "operator-predict@sentinel.local", "operator")
    viewer = _login(client, "viewer-predict@sentinel.local")
    operator = _login(client, "operator-predict@sentinel.local")

    assert client.get(f"{API}/predictive/overview", headers=viewer).status_code == 200
    assert client.post(f"{API}/predictive/analyze", json={}, headers=viewer).status_code == 403
    assert client.post(f"{API}/predictive/analyze", json={}, headers=operator).status_code == 200

    risks = client.get(f"{API}/predictive/risks", headers=operator)
    assert risks.status_code == 200
    items = risks.json()
    assert items
    assert items[0]["advisory"] is True and items[0]["creates_incident"] is False
    assert items[0]["target_name"] == "node-predict-01"
    risk_id = items[0]["id"]
    assert client.get(f"{API}/predictive/risks/{risk_id}", headers=viewer).status_code == 200
    assert client.get(f"{API}/predictive/risks/{uuid.uuid4()}", headers=viewer).status_code == 404

    # Operator may give feedback but cannot promote models.
    fb = client.post(
        f"{API}/predictive/feedback",
        json={"subject_type": "risk", "label": "dismissed", "subject_id": risk_id, "risk_id": risk_id},
        headers=operator,
    )
    assert fb.status_code == 201, fb.text
    assert client.post(f"{API}/predictive/feedback", json={"subject_type": "risk", "label": "dismissed", "subject_id": risk_id}, headers=viewer).status_code == 403
    assert client.post(f"{API}/predictive/models/predictive-risk-anomaly/promote", json={"version": "m11-deterministic-v1"}, headers=operator).status_code == 403

    assert client.get(f"{API}/predictive/anomalies", headers=viewer).status_code == 200
    assert client.get(f"{API}/predictive/profiles", headers=viewer).status_code == 200
    assert client.get(f"{API}/predictive/capacity", headers=viewer).status_code == 200
    topology = client.get(f"{API}/predictive/topology", headers=viewer)
    assert topology.status_code == 200
    assert "critical_services" in topology.json()["summary"]
    assert client.get(f"{API}/predictive/models", headers=viewer).status_code == 200
    drift = client.get(f"{API}/predictive/drift", headers=viewer)
    assert drift.status_code == 200
    assert "snapshots" in drift.json()
    assert client.get(f"{API}/predictive/feedback", headers=viewer).status_code == 200

    target_id = items[0]["target_id"]
    forecast = client.get(
        f"{API}/predictive/targets/{target_id}/forecast", params={"metric": "cpu_usage_percent", "horizon_hours": 48}, headers=viewer
    )
    assert forecast.status_code == 200, forecast.text
    assert forecast.json()["points"]


def test_evaluate_and_promote_via_api(client, auth, db):
    response = client.post(
        f"{API}/predictive/models/predictive-risk-anomaly/evaluate", json={"seed": 42}, headers=auth
    )
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["passed_gate"] is True
    assert record["metrics"]["precision"] >= 0.7

    candidate = client.post(
        f"{API}/predictive/models/predictive-risk-anomaly/versions",
        json={"version": "m11-candidate-api", "notes": "api candidate"},
        headers=auth,
    )
    assert candidate.status_code == 201, candidate.text
    evaluated = client.post(
        f"{API}/predictive/models/predictive-risk-anomaly/evaluate",
        json={"seed": 42, "version": "m11-candidate-api"},
        headers=auth,
    )
    assert evaluated.status_code == 200, evaluated.text
    promoted = client.post(
        f"{API}/predictive/models/predictive-risk-anomaly/promote",
        json={"version": "m11-candidate-api"},
        headers=auth,
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["status"] == "active"
    rolled = client.post(
        f"{API}/predictive/models/predictive-risk-anomaly/rollback", json={}, headers=auth
    )
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["version"] == "m11-deterministic-v1"
    events = client.get(f"{API}/predictive/models/predictive-risk-anomaly/events", headers=auth)
    assert events.status_code == 200
    assert len(events.json()) >= 2


def test_ensure_model_survives_concurrent_creation(db, monkeypatch):
    existing = registry.ensure_model(db)
    db.commit()
    original_scalar = db.scalar
    pending = {"hide": True}

    def scalar(statement, *args, **kwargs):
        if pending["hide"] and "predictive_models" in str(statement):
            pending["hide"] = False
            return None
        return original_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(db, "scalar", scalar)
    model = registry.ensure_model(db)
    db.commit()
    assert model.id == existing.id
    assert registry.active_version(model) is not None
