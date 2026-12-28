from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.models.alert import Alert
from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertSource,
    AlertStatus,
    DataQualityStatus,
    ErrorBudgetStatus,
    IncidentSLOImpactStatus,
    MetricComparator,
    ReliabilityReportType,
    SLOAlertRule,
    SLOAlertStatus,
    SLODataSource,
    SLIType,
    ServiceStatus,
)
from app.models.incident import Incident
from app.models.monitoring import ServiceCheck, TelemetrySample, TelemetryTarget
from app.models.slo import (
    BurnRateSample,
    ReliabilityReport,
    SLO,
    SLOAlert,
    SLOAlertTransition,
    SLOBudgetSnapshot,
    SLOIncidentLink,
)
from app.models.user import User
from app.sre.engine import (
    Counts,
    classify_burn_rate,
    classify_data_quality,
    compare_value,
    compute_budget,
    evaluate_burn_rule,
    normalize_policy,
)
from app.services.rca import RootCauseAnalyzer
from app.services.sre_service import SREService
from tests.conftest import API, create_service

TARGET_TIME = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _slo_payload(service_id: str, **overrides) -> dict:
    payload = {
        "service_id": service_id,
        "name": "Checkout availability",
        "description": "User-facing checkout availability",
        "sli_type": "availability",
        "data_source": "service_checks",
        "target_percent": 99.9,
        "window_days": 1,
        "evaluation_interval_seconds": 300,
        "owner": "Payments SRE",
        "labels": {"tier": "critical"},
        "good_event_definition": "HTTP probe succeeds",
        "bad_event_definition": "Probe degraded or down",
    }
    payload.update(overrides)
    return payload


def _make_slo(client, auth, service_id: str, **overrides):
    response = client.post(f"{API}/sre/slos", json=_slo_payload(service_id, **overrides), headers=auth)
    assert response.status_code == 201, response.text
    return response.json()["slo"]


def _make_service(client, auth, name="sre-checkout"):
    body = create_service(client, auth, name=name)
    assert body["name"] == name
    return body


def _seed_checks(db, service_id: str, end: datetime, count: int, spacing_seconds: int, bad: set[int] | None = None):
    bad = bad or set()
    sid = uuid.UUID(service_id)
    rows = []
    for i in range(count):
        ts = end - timedelta(seconds=spacing_seconds * (count - 1 - i))
        rows.append(
            ServiceCheck(
                service_id=sid,
                status=ServiceStatus.down if i in bad else ServiceStatus.healthy,
                response_time_ms=120 if i not in bad else None,
                message="seed",
                source="test",
                checked_at=ts,
            )
        )
    db.add_all(rows)
    db.commit()


def _make_user(db, email: str, role: str):
    user = User(
        email=email,
        full_name=f"Test {role}",
        hashed_password=hash_password("sentinel-demo"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str):
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "sentinel-demo"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


# ----------------------------------------------------------------- pure engine
def test_engine_budget_boundaries_are_deterministic():
    target = 99.9
    window_minutes = 30 * 24 * 60
    allowed = 1 - target / 100
    budget_total = window_minutes * allowed

    zero = compute_budget(Counts(good=0, bad=0), target_percent=target, window_minutes=window_minutes)
    assert zero.total_events == 0
    assert zero.status == ErrorBudgetStatus.insufficient_data
    assert zero.burn_rate is None
    assert zero.budget_remaining_minutes == pytest.approx(budget_total)

    healthy = compute_budget(Counts(good=9999, bad=1), target_percent=target, window_minutes=window_minutes)
    assert healthy.status == ErrorBudgetStatus.healthy
    assert healthy.sli_percent == pytest.approx(99.99)
    assert healthy.burn_rate == pytest.approx((1 / 10000) / allowed)
    assert healthy.budget_remaining_percent == pytest.approx(100 - (1 / 10000) / allowed * 100)

    # Exactly at the allowed bad ratio consumes the full budget -> exhausted.
    exact = compute_budget(Counts(good=999, bad=1), target_percent=target, window_minutes=window_minutes)
    assert exact.burn_rate == pytest.approx(1.0)
    assert exact.status == ErrorBudgetStatus.exhausted
    assert exact.budget_remaining_minutes == 0.0
    assert exact.budget_remaining_percent == 0.0
    assert exact.time_to_exhaustion_minutes is None

    # Just under the allowed ratio: burn < 1 and still healthy; remaining percent is derived.
    almost = compute_budget(Counts(good=1999, bad=1), target_percent=target, window_minutes=window_minutes)
    expected_bad_ratio = 1 / 2000
    expected_pct = 100 - (expected_bad_ratio / allowed) * 100
    assert almost.status == ErrorBudgetStatus.healthy
    assert almost.budget_remaining_percent == pytest.approx(expected_pct)

    # 100% bad: budget massively exceeded, clamped at zero remaining.
    total_bad = compute_budget(Counts(good=0, bad=10), target_percent=target, window_minutes=window_minutes)
    assert total_bad.status == ErrorBudgetStatus.exhausted
    assert total_bad.budget_remaining_percent == 0.0
    assert total_bad.sli_percent == 0.0

    # Amount of budget burned for a known bad ratio over a known window.
    comp = compute_budget(Counts(good=900, bad=100), target_percent=90.0, window_minutes=60)
    # allowed bad ratio = 0.10; observed bad ratio = 0.10 -> burn rate 1, full 6 min budget consumed.
    assert comp.allowed_bad_ratio == pytest.approx(0.1)
    assert comp.budget_total_minutes == pytest.approx(6.0)
    assert comp.burn_rate == pytest.approx(1.0)
    assert comp.budget_consumed_minutes == pytest.approx(6.0)
    assert comp.status == ErrorBudgetStatus.exhausted


def test_engine_warning_and_critical_boundaries():
    # target 90% => allowed bad ratio 0.10.
    # burn rate 0.8 -> 20% remaining -> warning (<=25%, >10%).
    warning = compute_budget(Counts(good=920, bad=80), target_percent=90.0, window_minutes=60)
    assert warning.burn_rate == pytest.approx(0.8)
    assert warning.budget_remaining_percent == pytest.approx(20.0)
    assert warning.status == ErrorBudgetStatus.warning
    # burn rate 0.92 -> 8% remaining -> critical (<=10%).
    critical = compute_budget(Counts(good=908, bad=92), target_percent=90.0, window_minutes=60)
    assert critical.budget_remaining_percent == pytest.approx(8.0)
    assert critical.status == ErrorBudgetStatus.critical


def test_engine_burn_classification_and_multi_window_rules():
    assert classify_burn_rate(None) == "unknown"
    assert classify_burn_rate(0.5) == "low"
    assert classify_burn_rate(1.0) == "elevated"
    assert classify_burn_rate(6.0) == "sustained"
    assert classify_burn_rate(14.4) == "rapid"

    # Short window burns >14.4x, long window below: pending, not exceeded.
    short_hot = evaluate_burn_rule(
        short_counts=Counts(good=0, bad=100),
        long_counts=Counts(good=9900, bad=100),
        threshold=14.4,
        target_percent=99.9,
    )
    assert short_hot["pending"] is True
    assert short_hot["exceeded"] is False
    # Both windows exceed -> firing condition.
    both = evaluate_burn_rule(
        short_counts=Counts(good=900, bad=100),
        long_counts=Counts(good=900, bad=100),
        threshold=14.4,
        target_percent=99.9,
    )
    assert both["exceeded"] is True
    assert both["pending"] is False

    policy = normalize_policy(None)
    assert [rule["rule"] for rule in policy] == ["fast_burn", "slow_burn", "ticket_burn"]
    assert [rule["threshold"] for rule in policy] == [14.4, 6.0, 1.0]
    with pytest.raises(ValueError):
        normalize_policy([{"rule": "bogus"}])


def test_engine_data_quality_and_compare():
    ok, _ = classify_data_quality(
        total_rows=10, valid_events=10, invalid_events=0, excluded_events=0,
        latest_age_seconds=5, expected_events=10, stale_after_seconds=60,
    )
    assert ok == DataQualityStatus.ok
    partial, _ = classify_data_quality(
        total_rows=6, valid_events=5, invalid_events=1, excluded_events=0,
        latest_age_seconds=5, expected_events=10, stale_after_seconds=60,
    )
    assert partial == DataQualityStatus.partial
    stale, _ = classify_data_quality(
        total_rows=10, valid_events=10, invalid_events=0, excluded_events=0,
        latest_age_seconds=61, expected_events=10, stale_after_seconds=60,
    )
    assert stale == DataQualityStatus.stale
    invalid, _ = classify_data_quality(
        total_rows=2, valid_events=0, invalid_events=2, excluded_events=0,
        latest_age_seconds=1, expected_events=10, stale_after_seconds=60,
    )
    assert invalid == DataQualityStatus.invalid
    missing, _ = classify_data_quality(
        total_rows=0, valid_events=0, invalid_events=0, excluded_events=0,
        latest_age_seconds=None, expected_events=10, stale_after_seconds=60,
    )
    assert missing == DataQualityStatus.missing
    assert compare_value(5, MetricComparator.lte, 5) is True
    assert compare_value(6, MetricComparator.lt, 5) is False


# ------------------------------------------------------------------ API + CRUD
def test_slo_lifecycle_versions_and_validation(client, auth, db):
    service = _make_service(client, auth, "slo-crud")
    slo = _make_slo(client, auth, service["id"])
    assert slo["version"] == 1
    assert slo["last_status"] is None

    versions = client.get(f"{API}/sre/slos/{slo['id']}/versions", headers=auth).json()
    assert len(versions) == 1
    assert versions[0]["change_type"] == "created"

    updated = client.patch(
        f"{API}/sre/slos/{slo['id']}",
        json={"target_percent": 99.5, "owner": "New Owner"},
        headers=auth,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["slo"]["target_percent"] == 99.5
    assert updated.json()["slo"]["version"] == 2
    versions = client.get(f"{API}/sre/slos/{slo['id']}/versions", headers=auth).json()
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["change_type"] == "updated"
    assert set(versions[0]["changed_fields"]) == {"target_percent", "owner"}

    duplicate = client.post(f"{API}/sre/slos", json=_slo_payload(service["id"]), headers=auth)
    assert duplicate.status_code == 409

    bad = client.post(
        f"{API}/sre/slos",
        json=_slo_payload(service["id"], name="Missing threshold", sli_type="latency"),
        headers=auth,
    )
    assert bad.status_code == 400

    bad_target = client.post(
        f"{API}/sre/slos",
        json=_slo_payload(service["id"], name="Bad target", target_percent=150),
        headers=auth,
    )
    assert bad_target.status_code == 422

    listed = client.get(f"{API}/sre/slos?service_id={service['id']}", headers=auth).json()
    assert listed["total"] == 1
    assert listed["items"][0]["service_name"] == "slo-crud"

    deleted = client.delete(f"{API}/sre/slos/{slo['id']}", headers=auth)
    assert deleted.status_code == 204
    assert client.get(f"{API}/sre/slos/{slo['id']}", headers=auth).status_code == 404


def test_slo_rbac_viewer_is_read_only(client, auth, db):
    service = _make_service(client, auth, "slo-rbac")
    slo = _make_slo(client, auth, service["id"])
    _make_user(db, "viewer@sentinel.local", "viewer")
    viewer_auth = _login(client, "viewer@sentinel.local")
    assert client.get(f"{API}/sre/slos/{slo['id']}", headers=viewer_auth).status_code == 200
    assert client.post(f"{API}/sre/slos", json=_slo_payload(service["id"], name="nope"), headers=viewer_auth).status_code == 403
    assert client.post(f"{API}/sre/slos/{slo['id']}/evaluate", headers=viewer_auth).status_code == 403
    assert client.post(
        f"{API}/sre/reports",
        json={
            "report_type": "weekly",
            "period_start": "2026-12-01T00:00:00Z",
            "period_end": "2026-12-08T00:00:00Z",
        },
        headers=viewer_auth,
    ).status_code == 403


# --------------------------------------------------------------- evaluation
def test_availability_evaluation_exact_budget_and_idempotency(client, auth, db):
    service = _make_service(client, auth, "slo-eval")
    slo = _make_slo(client, auth, service["id"], window_days=1, evaluation_interval_seconds=300)
    # 24 hourly checks ending at TARGET_TIME; one bad -> 23/24.
    _seed_checks(db, service["id"], TARGET_TIME, count=24, spacing_seconds=3600, bad={5})
    response = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate",
        json={"as_of": TARGET_TIME.isoformat()},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    comp = body["computation"]
    allowed = 1 - 99.9 / 100
    bad_ratio = 1 / 24
    burn = bad_ratio / allowed
    total_minutes = 1440
    budget_total = total_minutes * allowed
    consumed = budget_total * burn
    assert comp["good_events"] == 23
    assert comp["bad_events"] == 1
    assert comp["sli_percent"] == pytest.approx(23 / 24 * 100)
    assert comp["allowed_bad_ratio"] == pytest.approx(allowed)
    assert comp["budget_total_minutes"] == pytest.approx(budget_total)
    assert comp["burn_rate"] == pytest.approx(burn)
    assert comp["budget_consumed_minutes"] == pytest.approx(consumed)
    assert comp["budget_remaining_minutes"] == 0.0
    assert comp["status"] == "exhausted"
    assert comp["data_quality_status"] == "ok"
    assert body["snapshot"]["status"] == "exhausted"
    assert len(body["burn_samples"]) == 6

    # Re-evaluating the same instant is deterministic and does not duplicate rows.
    repeat = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate",
        json={"as_of": TARGET_TIME.isoformat()},
        headers=auth,
    ).json()
    assert repeat["computation"] == comp
    db.expire_all()
    snapshots = db.scalars(select(SLOBudgetSnapshot).where(SLOBudgetSnapshot.slo_id == uuid.UUID(slo["id"]))).all()
    assert len(snapshots) == 1
    samples = db.scalars(select(BurnRateSample).where(BurnRateSample.slo_id == uuid.UUID(slo["id"]))).all()
    assert len(samples) == 6

    # Live budget calculation without persisting matches the stored snapshot.
    budget = client.get(
        f"{API}/sre/slos/{slo['id']}/budget", params={"as_of": TARGET_TIME.isoformat()}, headers=auth
    ).json()
    assert budget["computation"]["burn_rate"] == pytest.approx(burn)
    assert len(client.get(f"{API}/sre/slos/{slo['id']}/snapshots", headers=auth).json()) == 1
    history = client.get(f"{API}/sre/slos/{slo['id']}/burn-history", headers=auth).json()
    assert {h["rule"] for h in history} == {"fast_burn", "slow_burn", "ticket_burn"}


def test_evaluation_handles_missing_stale_and_invalid_data(client, auth, db):
    service = _make_service(client, auth, "slo-quality")
    slo = _make_slo(client, auth, service["id"], name="No traffic")
    empty = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": TARGET_TIME.isoformat()}, headers=auth
    ).json()
    assert empty["computation"]["status"] == "insufficient_data"
    assert empty["computation"]["data_quality_status"] == "missing"
    assert empty["computation"]["burn_rate"] is None
    assert empty["snapshot"]["status"] == "insufficient_data"

    # Stale data: last check is far older than the staleness threshold.
    _seed_checks(db, service["id"], TARGET_TIME - timedelta(hours=8), count=24, spacing_seconds=3600)
    stale = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": TARGET_TIME.isoformat()}, headers=auth
    ).json()
    assert stale["computation"]["status"] == "insufficient_data"
    assert stale["computation"]["data_quality_status"] == "stale"

    # Telemetry metric SLO with invalid NaN values only -> invalid, insufficient_data.
    target = TelemetryTarget(
        name=f"quality-{uuid.uuid4().hex[:6]}",
        kind="host",
        job="node",
        instance="node-1",
        environment="production",
        description="",
        owner="",
    )
    db.add(target)
    db.commit()
    db.refresh(target)
    for i in range(10):
        db.add(
            TelemetrySample(
                target_id=target.id,
                metric="cpu_usage",
                value=math.nan if i < 5 else 0.2,
                collected_at=TARGET_TIME - timedelta(minutes=10 - i),
            )
        )
    db.commit()
    metric_slo = _make_slo(
        client,
        auth,
        service["id"],
        name="CPU latency proxy",
        sli_type="custom",
        data_source="telemetry_metric",
        telemetry_target_id=str(target.id),
        metric_name="cpu_usage",
        metric_comparator="<=",
        threshold_value=0.5,
        window_days=1,
        evaluation_interval_seconds=60,
    )
    result = client.post(
        f"{API}/sre/slos/{metric_slo['id']}/evaluate",
        json={"as_of": TARGET_TIME.isoformat()},
        headers=auth,
    ).json()
    # Mixed valid/invalid rows -> partial quality but still calculated from the valid rows.
    assert result["computation"]["data_quality_status"] == "partial"
    assert result["computation"]["good_events"] == 5
    assert result["computation"]["bad_events"] == 0
    assert result["computation"]["status"] == "healthy"
    assert "invalid" in result["computation"]["data_quality"]["reason"]

    # Only invalid rows -> invalid data quality, no SLO verdict.
    target2 = TelemetryTarget(
        name=f"invalid-{uuid.uuid4().hex[:6]}",
        kind="host",
        job="node",
        instance="node-2",
        environment="production",
        description="",
        owner="",
    )
    db.add(target2)
    db.commit()
    db.refresh(target2)
    db.add(TelemetrySample(target_id=target2.id, metric="cpu_usage", value=math.nan, collected_at=TARGET_TIME - timedelta(minutes=1)))
    db.commit()
    invalid_slo = _make_slo(
        client,
        auth,
        service["id"],
        name="Invalid only",
        sli_type="custom",
        data_source="telemetry_metric",
        telemetry_target_id=str(target2.id),
        metric_name="cpu_usage",
        metric_comparator="<=",
        threshold_value=0.5,
        window_days=1,
        evaluation_interval_seconds=60,
    )
    invalid = client.post(
        f"{API}/sre/slos/{invalid_slo['id']}/evaluate",
        json={"as_of": TARGET_TIME.isoformat()},
        headers=auth,
    ).json()
    assert invalid["computation"]["data_quality_status"] == "invalid"
    assert invalid["computation"]["status"] == "insufficient_data"


def test_fast_burn_creates_alert_transition_and_incident_link(client, auth, db):
    service = _make_service(client, auth, "slo-burn")
    slo = _make_slo(client, auth, service["id"], name="Burn test", target_percent=99.0, window_days=1)
    # Healthy long window with a hot last 5 minutes: 285 good hourly-ish checks are too sparse;
    # seed 5 minutes of mostly-down checks plus a day's worth of healthy checks every minute would be large.
    # Instead use 1-minute spacing for the last 20 minutes only: coverage is partial but the
    # short window is fully inside the data and burn exceeds 14.4x in both windows.
    end = TARGET_TIME
    for i in range(30):
        ts = end - timedelta(minutes=29 - i)
        bad = i >= 25
        db.add(
            ServiceCheck(
                service_id=uuid.UUID(service["id"]),
                status=ServiceStatus.down if bad else ServiceStatus.healthy,
                response_time_ms=100,
                message="seed",
                source="test",
                checked_at=ts,
            )
        )
    db.commit()
    result = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": end.isoformat()}, headers=auth
    ).json()
    fast = next(r for r in result["burn_rules"] if r["rule"] == "fast_burn")
    # 5 bad checks of 30 in the 1h window: bad ratio 5/30 vs allowed 1% -> 16.67x >= 14.4.
    # The 5m window contains the 5 bad checks plus one good check at the boundary -> 83.33x.
    assert fast["exceeded"] is True
    assert fast["long_burn_rate"] == pytest.approx((5 / 30) / 0.01)
    assert fast["short_burn_rate"] == pytest.approx((5 / 6) / 0.01)

    db.expire_all()
    slo_alert = db.scalars(
        select(SLOAlert).where(SLOAlert.slo_id == uuid.UUID(slo["id"]), SLOAlert.rule == SLOAlertRule.fast_burn)
    ).one()
    assert slo_alert.status == SLOAlertStatus.firing
    assert slo_alert.linked_alert_id is not None
    transitions = db.scalars(
        select(SLOAlertTransition).where(SLOAlertTransition.alert_id == slo_alert.id)
    ).all()
    assert transitions[-1].to_status == "firing"

    alert = db.get(Alert, slo_alert.linked_alert_id)
    assert alert.source == AlertSource.sre
    assert alert.rule == AlertRule.slo_burn_rate
    assert alert.status == AlertStatus.open
    assert alert.severity == AlertSeverity.critical
    assert alert.evidence["rule"] == "fast_burn"
    # Critical auto-created incident; the incident hook linked it back to the SLO.
    assert slo_alert.linked_incident_id is not None
    links = client.get(f"{API}/sre/slos/{slo['id']}/incidents", headers=auth).json()
    matching = [link for link in links if link["incident_id"] == str(slo_alert.linked_incident_id)]
    assert len(matching) == 1
    assert matching[0]["causal_claim"] == "correlation_only"
    assert matching[0]["link_basis"] in ("same_service_time_overlap", "same_service_bad_events")

    # Recover: add healthy checks at the same instant one minute later -> alerts resolve.
    recovery_end = end + timedelta(minutes=10)
    for i in range(10):
        db.add(
            ServiceCheck(
                service_id=uuid.UUID(service["id"]),
                status=ServiceStatus.healthy,
                response_time_ms=100,
                message="recover",
                source="test",
                checked_at=recovery_end - timedelta(minutes=9 - i),
            )
        )
    db.commit()
    recovered = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": recovery_end.isoformat()}, headers=auth
    ).json()
    fast_after = next(r for r in recovered["burn_rules"] if r["rule"] == "fast_burn")
    assert fast_after["exceeded"] is False
    db.expire_all()
    slo_alert = db.get(SLOAlert, slo_alert.id)
    assert slo_alert.status == SLOAlertStatus.resolved
    assert slo_alert.resolved_at is not None
    alert = db.get(Alert, slo_alert.linked_alert_id)
    assert alert.status == AlertStatus.resolved
    history = client.get(f"{API}/sre/slos/{slo['id']}/alert-history", headers=auth).json()
    own = [
        h for h in history
        if h["alert_id"] == str(slo_alert.id)
    ]
    assert {h["to_status"] for h in own} >= {"firing", "resolved"}


def test_budget_exhaustion_fires_dedicated_alert(client, auth, db):
    service = _make_service(client, auth, "slo-exhaust")
    slo = _make_slo(client, auth, service["id"], name="Exhaust", target_percent=99.9, window_days=1)
    _seed_checks(db, service["id"], TARGET_TIME, count=10, spacing_seconds=3600, bad={0, 1})
    result = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": TARGET_TIME.isoformat()}, headers=auth
    ).json()
    assert result["computation"]["status"] == "exhausted"
    db.expire_all()
    budget_alert = db.scalars(
        select(SLOAlert).where(
            SLOAlert.slo_id == uuid.UUID(slo["id"]), SLOAlert.rule == SLOAlertRule.budget_exhausted
        )
    ).one()
    assert budget_alert.status == SLOAlertStatus.firing
    linked = db.get(Alert, budget_alert.linked_alert_id)
    assert linked.rule == AlertRule.error_budget_exhausted
    assert linked.status == AlertStatus.open
    # Overview and violations reflect the exhausted SLO.
    overview = client.get(f"{API}/sre/overview", headers=auth).json()
    assert overview["totals"]["exhausted"] == 1
    assert overview["totals"]["active_slos"] == 1
    assert overview["slos_at_risk"][0]["slo"]["id"] == slo["id"]
    risks = client.get(f"{API}/sre/risks/services", headers=auth).json()
    assert risks[0]["worst_status"] == "exhausted"
    violations = client.get(f"{API}/sre/violations", headers=auth).json()
    assert any(v["kind"] == "budget_violation" for v in violations)
    recs = client.get(f"{API}/sre/recommendations", headers=auth).json()
    codes = {r["code"] for r in recs[0]["recommendations"]}
    assert "prioritize_reliability" in codes
    assert all(r["advisory"] and r["requires_approval"] for r in recs[0]["recommendations"])


# ----------------------------------------------------------- incident impact
def test_incident_lifecycle_links_slo_impact_and_rca_context(client, auth, db):
    service = _make_service(client, auth, "slo-incident")
    slo = _make_slo(client, auth, service["id"], name="Incident availability", target_percent=99.5, window_days=1)
    # Budget near exhaustion so the incident threatens the objective.
    _seed_checks(db, service["id"], TARGET_TIME, count=10, spacing_seconds=60, bad={7, 8, 9, 6})
    evaluate = client.post(
        f"{API}/sre/slos/{slo['id']}/evaluate", json={"as_of": TARGET_TIME.isoformat()}, headers=auth
    ).json()
    assert evaluate["computation"]["status"] == "exhausted"

    response = client.post(
        f"{API}/incidents",
        json={
            "title": "Checkout degraded",
            "summary": "Synthetic incident for SLO linkage",
            "severity": "high",
            "service_id": service["id"],
        },
        headers=auth,
    )
    assert response.status_code == 201, response.text
    incident = response.json()
    links = [l for l in client.get(f"{API}/sre/slos/{slo['id']}/incidents", headers=auth).json() if l["incident_id"] == incident["id"]]
    assert len(links) == 1
    link = links[0]
    assert link["status"] == "open"
    assert link["incident_id"] == incident["id"]
    assert link["threatens_objective"] is True
    assert link["causal_claim"] == "correlation_only"
    assert link["link_basis"] in ("same_service_time_overlap", "same_service_bad_events")

    # Add bad checks during the incident, then resolve it -> actual impact recorded.
    created_at = datetime.fromisoformat(incident["created_at"])
    db.add_all(
        [
            ServiceCheck(
                service_id=uuid.UUID(service["id"]),
                status=ServiceStatus.down,
                response_time_ms=None,
                message="incident",
                source="test",
                checked_at=created_at + timedelta(milliseconds=i + 1),
            )
            for i in range(3)
        ]
    )
    db.commit()
    resolved = client.post(
        f"{API}/incidents/{incident['id']}/status",
        json={"status": "resolved", "message": "Recovered", "resolution_summary": "Rolled back"},
        headers=auth,
    )
    assert resolved.status_code == 200, resolved.text
    db.expire_all()
    stored = db.scalars(
        select(SLOIncidentLink).where(SLOIncidentLink.incident_id == uuid.UUID(incident["id"]))
    ).one()
    assert stored.status == IncidentSLOImpactStatus.resolved
    assert stored.actual_impact_recorded_at is not None
    assert stored.impact_ended_at is not None
    assert stored.actual_budget_minutes is not None
    assert stored.bad_events == 3

    # RCA consumes the SLO context as correlational evidence.
    incident_row = db.get(Incident, uuid.UUID(incident["id"]))
    analysis = RootCauseAnalyzer(db).analyze(incident_row)
    slo_items = [item for item in analysis.evidence if item.type == "slo"]
    assert len(slo_items) == 1
    assert slo_items[0].details["slo_id"] == slo["id"]
    assert slo_items[0].details["causal_claim"] == "correlation_only"

    impacts = client.get(f"{API}/sre/incident-impacts", headers=auth).json()
    matching = [item for item in impacts if item["incident_id"] == incident["id"]]
    assert len(matching) == 1


# ------------------------------------------------------- recalc and reports
def test_historical_recalculation_and_deterministic_reports(client, auth, db):
    service = _make_service(client, auth, "slo-recalc")
    slo = _make_slo(client, auth, service["id"], name="Recalc", target_percent=99.0, window_days=1)
    start = TARGET_TIME - timedelta(days=1)
    end = TARGET_TIME
    # One check every 15 minutes across the day for two days; first day has 4 bad checks.
    base = end - timedelta(days=2)
    for i in range(192):
        bad = i in {20, 40, 60, 80}
        db.add(
            ServiceCheck(
                service_id=uuid.UUID(service["id"]),
                status=ServiceStatus.down if bad else ServiceStatus.healthy,
                response_time_ms=50,
                message="seed",
                source="test",
                checked_at=base + timedelta(minutes=15 * i),
            )
        )
    db.commit()
    recalc = client.post(
        f"{API}/sre/slos/{slo['id']}/recalculate",
        json={"start": start.isoformat(), "end": end.isoformat(), "step_hours": 6},
        headers=auth,
    )
    assert recalc.status_code == 200, recalc.text
    body = recalc.json()
    assert body["snapshots_created"] == 5
    assert len({s["as_of"] for s in body["snapshots"]}) == 5
    # Re-running the same range upserts and does not create duplicate snapshots.
    again = client.post(
        f"{API}/sre/slos/{slo['id']}/recalculate",
        json={"start": start.isoformat(), "end": end.isoformat(), "step_hours": 6},
        headers=auth,
    ).json()
    assert again["snapshots_created"] == 5
    db.expire_all()
    stored = db.scalars(select(SLOBudgetSnapshot).where(SLOBudgetSnapshot.slo_id == uuid.UUID(slo["id"]))).all()
    assert len(stored) == 5

    report_payload = {
        "report_type": "weekly",
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
    }
    first = client.post(f"{API}/sre/reports", json=report_payload, headers=auth)
    assert first.status_code == 201, first.text
    second = client.post(f"{API}/sre/reports", json=report_payload, headers=auth).json()
    first_body = first.json()
    assert first_body["content"] == second["content"]
    assert first_body["parameters"]["evaluated_at"] == end.isoformat()
    assert first_body["summary"]["slo_count"] == 1
    summary = first_body["content"]["slos"][0]
    assert summary["evaluation_count"] == 5
    assert summary["violations"] >= 1

    for report_type in (
        "monthly",
        "budget_consumption",
        "service_comparison",
        "incident_impact",
        "reliability_trend",
    ):
        resp = client.post(
            f"{API}/sre/reports",
            json={**report_payload, "report_type": report_type},
            headers=auth,
        )
        assert resp.status_code == 201, (report_type, resp.text)
    listed = client.get(f"{API}/sre/reports", headers=auth).json()
    assert listed["total"] == 7
    fetched = client.get(f"{API}/sre/reports/{first_body['id']}", headers=auth).json()
    assert fetched["title"] == first_body["title"]
    assert client.get(f"{API}/sre/reports/{uuid.uuid4()}", headers=auth).status_code == 404


def test_scheduler_evaluates_due_slos_only(client, auth, db):
    service = _make_service(client, auth, "slo-scheduler")
    slo = _make_slo(client, auth, service["id"], name="Scheduled", evaluation_interval_seconds=300)
    _seed_checks(db, service["id"], TARGET_TIME, count=10, spacing_seconds=300)
    service_svc = SREService(db)
    slo_row = service_svc.get_slo(uuid.UUID(slo["id"]))
    assert [s.id for s in service_svc.due_slos(TARGET_TIME)] == [slo_row.id]
    count = service_svc.run_scheduled_evaluation(TARGET_TIME)
    assert count == 1
    db.expire_all()
    slo_row = db.get(SLO, uuid.UUID(slo["id"]))
    assert slo_row.last_evaluated_at == TARGET_TIME
    assert slo_row.last_status == ErrorBudgetStatus.healthy
    assert service_svc.due_slos(TARGET_TIME + timedelta(seconds=299)) == []
    assert [s.id for s in service_svc.due_slos(TARGET_TIME + timedelta(seconds=300))] == [slo_row.id]
    assert slo_row.last_sli_percent == pytest.approx(100.0)


def test_normalize_policy_keeps_defaults_for_unmentioned_rules():
    from app.sre.engine import DEFAULT_BURN_POLICY

    policy = normalize_policy([{"rule": "fast_burn", "threshold": "20"}])
    assert [rule["rule"] for rule in policy] == ["fast_burn", "slow_burn", "ticket_burn"]
    assert policy[0]["threshold"] == pytest.approx(20.0)
    defaults = {rule["rule"]: rule for rule in DEFAULT_BURN_POLICY}
    assert policy[1] == defaults["slow_burn"]
    assert policy[2] == defaults["ticket_burn"]
    assert normalize_policy({"rules": [{"rule": "ticket_burn", "threshold": 2}]})[0]["rule"] == "fast_burn"


def test_due_slos_limit_applies_after_due_filtering(client, auth, db):
    service = _make_service(client, auth, "slo-scheduler-limit")
    recent = _make_slo(client, auth, service["id"], name="RecentlyRun", evaluation_interval_seconds=300)
    stale = _make_slo(client, auth, service["id"], name="StaleRun", evaluation_interval_seconds=300)
    _seed_checks(db, service["id"], TARGET_TIME, count=10, spacing_seconds=300)
    service_svc = SREService(db)
    ids = {item["name"]: uuid.UUID(item["id"]) for item in (recent, stale)}
    service_svc.evaluate_slo(
        service_svc.get_slo(ids["RecentlyRun"]),
        as_of=TARGET_TIME - timedelta(seconds=60),
        persist=True,
        evaluate_alerts=True,
    )
    service_svc.evaluate_slo(
        service_svc.get_slo(ids["StaleRun"]),
        as_of=TARGET_TIME - timedelta(seconds=600),
        persist=True,
        evaluate_alerts=True,
    )
    db.expire_all()
    assert [s.id for s in service_svc.due_slos(TARGET_TIME)] == [ids["StaleRun"]]
    assert [s.id for s in service_svc.due_slos(TARGET_TIME, limit=1)] == [ids["StaleRun"]]
    both = service_svc.due_slos(TARGET_TIME + timedelta(seconds=301), limit=5)
    assert [s.id for s in both] == [ids["RecentlyRun"], ids["StaleRun"]]
    assert [s.id for s in service_svc.due_slos(TARGET_TIME + timedelta(seconds=301), limit=1)] == [both[0].id]
