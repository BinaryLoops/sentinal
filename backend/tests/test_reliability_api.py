"""Milestone 16 P3: reliability, resilience and recovery-readiness API tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import API, create_service

REL = f"{API}/reliability"


def _key() -> str:
    return uuid.uuid4().hex


def _headers(auth, key=None) -> dict:
    headers = dict(auth)
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _profile_payload(service_id: str, **overrides) -> dict:
    payload = {
        "service_id": service_id,
        "criticality": "critical",
        "recovery_pattern": "warm_standby",
        "rto_minutes": 60,
        "rpo_minutes": 15,
        "business_function": "Checkout",
        "business_impact_description": "Revenue impact",
        "owner": "Payments",
        "notes": "primary profile",
        "change_summary": "initial",
    }
    payload.update(overrides)
    return payload


def _update_payload(**overrides) -> dict:
    payload = {
        "criticality": "high",
        "recovery_pattern": "pilot_light",
        "rto_minutes": 120,
        "rpo_minutes": 30,
        "business_function": "Checkout",
        "business_impact_description": "Revenue impact",
        "owner": "Payments",
        "notes": "updated",
        "expected_version": 1,
        "change_summary": "updated",
    }
    payload.update(overrides)
    return payload


def _create_profile(client, auth, service_id: str, **overrides) -> dict:
    overrides.setdefault("idempotency_key", _key())
    response = client.post(f"{REL}/profiles", json=_profile_payload(service_id, **overrides), headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _finding_payload(service_id: str | None = None, **overrides) -> dict:
    payload = {
        "finding_type": "backup_coverage_gap",
        "severity": "high",
        "title": "Backup coverage gap",
        "summary": "Primary database has no backup policy",
        "target_type": "service",
        "target_ref": "checkout-api",
    }
    if service_id:
        payload["service_id"] = service_id
    payload.update(overrides)
    return payload


def _create_finding(client, auth, service_id: str | None = None, **overrides) -> dict:
    overrides.setdefault("idempotency_key", _key())
    response = client.post(f"{REL}/findings", json=_finding_payload(service_id, **overrides), headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _resource(client, auth, name: str, kind: str = "database") -> dict:
    payload = {"name": name, "kind": kind, "baseline_utilization": 55.0}
    response = client.post(f"{API}/twin/resources", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


# --- overview and reports -------------------------------------------------


def test_reliability_endpoints_require_authentication(client):
    for method, path in (
        ("get", f"{REL}/overview"),
        ("get", f"{REL}/reports/posture"),
        ("get", f"{REL}/profiles"),
        ("get", f"{REL}/findings"),
        ("get", f"{REL}/scores"),
        ("get", f"{REL}/services/{uuid.uuid4()}/controls"),
        ("get", f"{REL}/objectives"),
        ("get", f"{REL}/evidence"),
        ("get", f"{REL}/dependencies/graph"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code in (401, 403), (path, response.status_code)


def test_overview_and_posture_report(client, auth):
    service = create_service(client, auth, name="overview-svc")
    overview = client.get(f"{REL}/overview", headers=auth)
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["services_total"] >= 1
    assert body["services_profiled"] == 0
    assert "top_findings" in body
    assert "data_gaps" in body
    assert "recent_analyses" in body

    _create_profile(client, auth, service["id"])
    _create_finding(client, auth, service["id"])
    report = client.get(f"{REL}/reports/posture", headers=auth)
    assert report.status_code == 200, report.text
    report_body = report.json()
    assert report_body["services_profiled"] >= 1
    assert report_body["open_findings"] >= 1
    assert isinstance(report_body["findings"], list)
    assert isinstance(report_body["recommendations"], list)


# --- profiles --------------------------------------------------------------


def test_profile_lifecycle(client, auth):
    service = create_service(client, auth, name="profile-svc")
    listed = client.get(f"{REL}/profiles", headers=auth)
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["total"] == 0

    payload = _profile_payload(service["id"], idempotency_key="prof-idem-1")
    created = client.post(f"{REL}/profiles", json=payload, headers=auth)
    assert created.status_code == 201, created.text
    profile = created.json()
    assert profile["version"] == 1
    assert profile["service_name"] == "profile-svc"
    assert profile["service_id"] == service["id"]
    assert profile["rto_minutes"] == 60
    assert profile["open_findings"] == 0
    profile_id = profile["id"]

    replay = client.post(f"{REL}/profiles", json=payload, headers=auth)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == profile_id
    assert replay.headers.get("idempotent-replayed") == "true"

    duplicate = client.post(
        f"{REL}/profiles",
        json=_profile_payload(service["id"], idempotency_key=_key()),
        headers=auth,
    )
    assert duplicate.status_code == 409, duplicate.text

    conflict = client.post(
        f"{REL}/profiles",
        json=_profile_payload(service["id"], notes="different body", idempotency_key="prof-idem-1"),
        headers=auth,
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["details"]["code"] == "idempotency_conflict"

    fetched = client.get(f"{REL}/profiles/{profile_id}", headers=auth)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == profile_id

    missing = client.get(f"{REL}/profiles/{uuid.uuid4()}", headers=auth)
    assert missing.status_code == 404

    stale = client.put(
        f"{REL}/profiles/{profile_id}", json=_update_payload(expected_version=99), headers=auth
    )
    assert stale.status_code == 409, stale.text

    updated = client.put(f"{REL}/profiles/{profile_id}", json=_update_payload(), headers=auth)
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    assert updated.json()["rto_minutes"] == 120

    versions = client.get(f"{REL}/profiles/{profile_id}/versions", headers=auth)
    assert versions.status_code == 200, versions.text
    versions_body = versions.json()
    assert [v["version"] for v in versions_body["items"]] == [2, 1]
    assert versions_body["total"] == 2

    service_view = client.get(f"{REL}/services/{service['id']}/reliability", headers=auth)
    assert service_view.status_code == 200, service_view.text
    assert service_view.json()["profile"]["id"] == profile_id
    assert service_view.json()["latest_score"] is None

    filtered = client.get(f"{REL}/profiles", params={"service_id": service["id"]}, headers=auth)
    assert filtered.status_code == 200
    assert len(filtered.json()["items"]) == 1

    deleted = client.delete(f"{REL}/profiles/{profile_id}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"{REL}/profiles/{profile_id}", headers=auth).status_code == 404
    assert client.delete(f"{REL}/profiles/{profile_id}", headers=auth).status_code == 404


def test_profile_validation_and_missing_service(client, auth):
    payload = _profile_payload(str(uuid.uuid4()), idempotency_key=_key())
    response = client.post(f"{REL}/profiles", json=payload, headers=auth)
    assert response.status_code == 404, response.text

    bad = _profile_payload(str(uuid.uuid4()), rto_minutes=0, idempotency_key=_key())
    response = client.post(f"{REL}/profiles", json=bad, headers=auth)
    assert response.status_code == 422, response.text

    response = client.get(f"{REL}/services/{uuid.uuid4()}/reliability", headers=auth)
    assert response.status_code == 404


# --- analyses and dependencies --------------------------------------------


def test_analysis_lifecycle_and_idempotency(client, auth):
    service = create_service(client, auth, name="analysis-svc")
    body = {"analysis_type": "dependency_graph", "idempotency_key": "analysis-idem-1"}
    first = client.post(f"{REL}/analyses", json=body, headers=auth)
    assert first.status_code == 201, first.text
    analysis = first.json()
    assert analysis["status"] == "completed"
    assert analysis["analysis_type"] == "dependency_graph"
    assert analysis["result"]["graph"]["nodes"] is not None
    analysis_id = analysis["id"]

    replay = client.post(f"{REL}/analyses", json=body, headers=auth)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == analysis_id
    assert replay.headers.get("idempotent-replayed") == "true"

    conflict = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "posture", "idempotency_key": "analysis-idem-1"},
        headers=auth,
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["details"]["code"] == "idempotency_conflict"

    listed = client.get(f"{REL}/analyses", headers=auth)
    assert listed.status_code == 200
    assert any(item["id"] == analysis_id for item in listed.json()["items"])

    fetched = client.get(f"{REL}/analyses/{analysis_id}", headers=auth)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == analysis_id

    missing = client.get(f"{REL}/analyses/{uuid.uuid4()}", headers=auth)
    assert missing.status_code == 404

    spof = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "spof", "persist_findings": True, "idempotency_key": _key()},
        headers=auth,
    )
    assert spof.status_code == 201, spof.text
    assert spof.json()["status"] == "completed"

    posture = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "posture", "idempotency_key": _key()},
        headers=auth,
    )
    assert posture.status_code == 201, posture.text
    assert posture.json()["result"]["services_total"] >= 1

    score_analysis = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "score", "service_id": service["id"], "idempotency_key": _key()},
        headers=auth,
    )
    assert score_analysis.status_code == 201, score_analysis.text
    assert score_analysis.json()["result"]["scores"][0]["service_id"] == service["id"]

    missing_service = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "score", "service_id": str(uuid.uuid4()), "idempotency_key": _key()},
        headers=auth,
    )
    assert missing_service.status_code == 404

    invalid = client.post(
        f"{REL}/analyses", json={"analysis_type": "nonsense", "idempotency_key": _key()}, headers=auth
    )
    assert invalid.status_code == 422


def test_dependency_endpoints(client, auth):
    resource = _resource(client, auth, "order-db")

    graph = client.get(f"{REL}/dependencies/graph", headers=auth)
    assert graph.status_code == 200, graph.text
    assert "graph" in graph.json()
    assert "engine_version" in graph.json()

    failure = client.get(f"{REL}/dependencies/failure-analysis", headers=auth)
    assert failure.status_code == 200, failure.text
    assert failure.json()["simulated"] is False
    assert "single_points_of_failure" in failure.json() or "findings" in failure.json()

    cascade = client.get(
        f"{REL}/dependencies/cascade", params={"start_instance": resource["name"]}, headers=auth
    )
    assert cascade.status_code == 200, cascade.text
    assert cascade.json()["cascade"]["source"]["id"] == f"resource:{resource['id']}"

    cascade_missing = client.get(
        f"{REL}/dependencies/cascade", params={"start_instance": "does-not-exist"}, headers=auth
    )
    assert cascade_missing.status_code == 404

    blast = client.get(
        f"{REL}/dependencies/blast-radius", params={"start_instance": resource["name"]}, headers=auth
    )
    assert blast.status_code == 200, blast.text
    assert blast.json()["blast_radius"]["source"]["id"] == f"resource:{resource['id']}"

    missing = client.get(f"{REL}/dependencies/blast-radius", headers=auth)
    assert missing.status_code == 400

    cascade_analysis = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "cascade", "target_instance": resource["name"], "idempotency_key": _key()},
        headers=auth,
    )
    assert cascade_analysis.status_code == 201, cascade_analysis.text

    blast_analysis = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "blast_radius", "target_instance": resource["name"], "idempotency_key": _key()},
        headers=auth,
    )
    assert blast_analysis.status_code == 201, blast_analysis.text

    failed = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "cascade", "target_instance": "missing-node", "idempotency_key": _key()},
        headers=auth,
    )
    assert failed.status_code == 404


# --- findings --------------------------------------------------------------


def test_finding_lifecycle_and_transitions(client, auth):
    service = create_service(client, auth, name="finding-svc")
    payload = _finding_payload(service["id"], idempotency_key="finding-idem-1")
    created = client.post(f"{REL}/findings", json=payload, headers=auth)
    assert created.status_code == 201, created.text
    finding = created.json()
    assert finding["status"] == "open"
    assert finding["finding_type"] == "backup_coverage_gap"
    finding_id = finding["id"]

    replay = client.post(f"{REL}/findings", json=payload, headers=auth)
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == finding_id
    assert replay.headers.get("idempotent-replayed") == "true"

    duplicate = client.post(
        f"{REL}/findings",
        json=_finding_payload(service["id"], title="Same natural key", idempotency_key=_key()),
        headers=auth,
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["id"] == finding_id
    assert duplicate.headers.get("idempotent-replayed") == "true"

    auto_only = client.post(
        f"{REL}/findings",
        json=_finding_payload(
            service["id"],
            finding_type="single_point_of_failure",
            target_ref="other",
            idempotency_key=_key(),
        ),
        headers=auth,
    )
    assert auto_only.status_code == 422, auto_only.text

    listed = client.get(f"{REL}/findings", params={"status": "open"}, headers=auth)
    assert listed.status_code == 200
    assert any(item["id"] == finding_id for item in listed.json()["items"])
    assert listed.json()["total"] == 1

    fetched = client.get(f"{REL}/findings/{finding_id}", headers=auth)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == finding_id
    assert client.get(f"{REL}/findings/{uuid.uuid4()}", headers=auth).status_code == 404

    ack_key = _key()
    ack_body = {"note": "investigating"}
    acked = client.post(
        f"{REL}/findings/{finding_id}/acknowledge",
        json=ack_body,
        headers=_headers(auth, ack_key),
    )
    assert acked.status_code == 200, acked.text
    assert acked.json()["status"] == "acknowledged"

    ack_replay = client.post(
        f"{REL}/findings/{finding_id}/acknowledge",
        json=ack_body,
        headers=_headers(auth, ack_key),
    )
    assert ack_replay.status_code == 200, ack_replay.text
    assert ack_replay.headers.get("idempotent-replayed") == "true"
    assert ack_replay.json()["status"] == "acknowledged"

    again_ack = client.post(
        f"{REL}/findings/{finding_id}/acknowledge", headers=_headers(auth, _key())
    )
    assert again_ack.status_code == 409, again_ack.text
    assert again_ack.json()["error"]["details"]["current_status"] == "acknowledged"

    past = client.post(
        f"{REL}/findings/{finding_id}/risk-accept",
        json={"reason": "accepted", "until": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
        headers=_headers(auth, _key()),
    )
    assert past.status_code == 422, past.text

    accepted = client.post(
        f"{REL}/findings/{finding_id}/risk-accept",
        json={"reason": "accepted for now", "until": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()},
        headers=_headers(auth, _key()),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "risk_accepted"

    reopened = client.post(
        f"{REL}/findings/{finding_id}/reopen", headers=_headers(auth, _key())
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "open"

    resolve_key = _key()
    resolve_body = {"resolution_note": "backup policy added"}
    resolved = client.post(
        f"{REL}/findings/{finding_id}/resolve",
        json=resolve_body,
        headers=_headers(auth, resolve_key),
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"

    resolve_replay = client.post(
        f"{REL}/findings/{finding_id}/resolve",
        json=resolve_body,
        headers=_headers(auth, resolve_key),
    )
    assert resolve_replay.status_code == 200, resolve_replay.text
    assert resolve_replay.headers.get("idempotent-replayed") == "true"

    invalid = client.post(
        f"{REL}/findings/{finding_id}/acknowledge", headers=_headers(auth, _key())
    )
    assert invalid.status_code == 409, invalid.text
    assert invalid.json()["error"]["details"]["current_status"] == "resolved"

    again = client.post(
        f"{REL}/findings/{finding_id}/resolve",
        json={"resolution_note": "again"},
        headers=_headers(auth, _key()),
    )
    assert again.status_code == 409, again.text
    assert again.json()["error"]["details"]["current_status"] == "resolved"


def test_link_finding_incident(client, auth):
    service = create_service(client, auth, name="link-svc")
    finding = _create_finding(client, auth, service["id"], title="Linkable finding")
    incident = client.post(
        f"{API}/incidents",
        json={"title": "Linked incident", "summary": "context", "severity": "high"},
        headers=auth,
    )
    assert incident.status_code == 201, incident.text
    incident_id = incident.json()["id"]

    link_key = _key()
    linked = client.post(
        f"{REL}/findings/{finding['id']}/link-incident",
        json={"incident_id": incident_id},
        headers=_headers(auth, link_key),
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["id"] == finding["id"]

    replay = client.post(
        f"{REL}/findings/{finding['id']}/link-incident",
        json={"incident_id": incident_id},
        headers=_headers(auth, link_key),
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("idempotent-replayed") == "true"

    missing = client.post(
        f"{REL}/findings/{finding['id']}/link-incident",
        json={"incident_id": str(uuid.uuid4())},
        headers=_headers(auth, _key()),
    )
    assert missing.status_code == 404, missing.text


# --- scores ----------------------------------------------------------------


def test_scores_compute_list_latest_history(client, auth):
    service = create_service(client, auth, name="score-svc")
    _create_profile(client, auth, service["id"])

    no_score = client.get(f"{REL}/scores/services/{service['id']}/latest", headers=auth)
    assert no_score.status_code == 404

    computed = client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [service["id"]], "force": True},
        headers=_headers(auth, _key()),
    )
    assert computed.status_code == 200, computed.text
    snapshots = computed.json()
    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap["service_id"] == service["id"]
    assert 0 <= snap["overall_score"] <= 100
    assert snap["grade"] in ("a", "b", "c", "d", "f")
    assert snap["service_name"] == "score-svc"

    listed = client.get(f"{REL}/scores", params={"service_id": service["id"]}, headers=auth)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1
    assert listed.json()["total"] == 1

    latest = client.get(f"{REL}/scores/services/{service['id']}/latest", headers=auth)
    assert latest.status_code == 200, latest.text
    assert latest.json()["id"] == snap["id"]

    history = client.get(f"{REL}/scores/services/{service['id']}/history", headers=auth)
    assert history.status_code == 200
    assert history.json()["items"][0]["id"] == snap["id"]

    throttled = client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [service["id"]]},
        headers=_headers(auth, _key()),
    )
    assert throttled.status_code == 200, throttled.text
    assert throttled.json()[0]["id"] == snap["id"]

    missing = client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [str(uuid.uuid4())]},
        headers=_headers(auth, _key()),
    )
    assert missing.status_code == 404

    assert client.get(f"{REL}/scores/services/{uuid.uuid4()}/latest", headers=auth).status_code == 404


def test_compute_scores_idempotency(client, auth):
    service = create_service(client, auth, name="score-idem-svc")
    _create_profile(client, auth, service["id"])
    key = _key()
    body = {"service_ids": [service["id"]], "force": True}

    first = client.post(f"{REL}/scores/compute", json=body, headers=_headers(auth, key))
    assert first.status_code == 200, first.text
    snapshot_id = first.json()[0]["id"]

    replay = client.post(f"{REL}/scores/compute", json=body, headers=_headers(auth, key))
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("idempotent-replayed") == "true"
    assert [row["id"] for row in replay.json()] == [snapshot_id]

    listed = client.get(f"{REL}/scores", params={"service_id": service["id"]}, headers=auth)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    conflict = client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [service["id"]], "force": False},
        headers=_headers(auth, key),
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["details"]["code"] == "idempotency_conflict"

    missing_key = client.post(f"{REL}/scores/compute", json=body, headers=auth)
    assert missing_key.status_code == 422, missing_key.text
    assert missing_key.json()["error"]["details"]["reason"] == "idempotency_key_required"


# --- controls --------------------------------------------------------------


def test_control_upsert_list_and_conflicts(client, auth):
    service = create_service(client, auth, name="control-svc")
    base = f"{REL}/services/{service['id']}/controls"
    listed = client.get(base, headers=auth)
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["total"] == 0

    payload = {
        "control_type": "timeout",
        "target_ref": "order-api",
        "expectation": {"measured_field": "timeout_ms", "required_fields": ["timeout_ms"], "timeout_ms": {"min": 1}},
        "observed_value": {"timeout_ms": 5000},
        "observation_source": "manual_attestation",
        "evidence": {"note": "configured"},
    }
    create_key = _key()
    created = client.post(base, json=payload, headers=_headers(auth, create_key))
    assert created.status_code == 201, created.text
    control = created.json()
    assert control["version"] == 1
    assert control["control_type"] == "timeout"
    assert control["assessment_status"] in ("compliant", "gap", "unknown", "not_applicable")

    replay = client.post(base, json=payload, headers=_headers(auth, create_key))
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("idempotent-replayed") == "true"
    assert replay.json()["id"] == control["id"]
    assert replay.json()["version"] == 1

    stale = client.post(
        base,
        json={**payload, "expected_version": 5},
        headers=_headers(auth, _key()),
    )
    assert stale.status_code == 409, stale.text

    updated = client.post(
        base,
        json={**payload, "observed_value": {"timeout_ms": 2500}, "expected_version": 1},
        headers=_headers(auth, _key()),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2

    missing_evidence = client.post(
        base,
        json={
            "control_type": "retry_policy",
            "target_ref": "order-api",
            "recommendation_applied": True,
        },
        headers=_headers(auth, _key()),
    )
    assert missing_evidence.status_code == 422, missing_evidence.text

    bad_type = client.post(
        base,
        json={"control_type": "not-a-control"},
        headers=_headers(auth, _key()),
    )
    assert bad_type.status_code == 422

    attested = client.post(
        base,
        json={
            "control_type": "retry_policy",
            "target_ref": "order-api",
            "recommendation_applied": True,
            "applied_evidence": {"change_ticket": "CHG-1234"},
        },
        headers=_headers(auth, _key()),
    )
    assert attested.status_code == 201, attested.text
    assert attested.json()["recommendation_applied"] is True

    listed = client.get(base, headers=auth)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 2
    assert listed.json()["total"] == 2

    filtered = client.get(base, params={"control_type": "timeout"}, headers=auth)
    assert filtered.status_code == 200
    assert len(filtered.json()["items"]) == 1

    unknown_service = client.post(
        f"{REL}/services/{uuid.uuid4()}/controls",
        json=payload,
        headers=_headers(auth, _key()),
    )
    assert unknown_service.status_code == 404


# --- objectives ------------------------------------------------------------


def test_objectives_and_trend(client, auth):
    service = create_service(client, auth, name="objective-svc")
    empty = client.get(f"{REL}/objectives", headers=auth)
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0

    _create_profile(client, auth, service["id"])
    listed = client.get(f"{REL}/objectives", headers=auth)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert len(items) == 1
    objective = items[0]
    assert objective["service_id"] == service["id"]
    assert objective["rto_target_minutes"] == 60
    assert objective["rpo_target_minutes"] == 15
    assert objective["compliance"] in ("met", "missed", "unknown", "partial")
    assert objective["measurement_stale"] is True

    filtered = client.get(f"{REL}/objectives", params={"service_id": service["id"]}, headers=auth)
    assert filtered.status_code == 200
    assert len(filtered.json()["items"]) == 1

    trend = client.get(f"{REL}/objectives/services/{service['id']}/trend", headers=auth)
    assert trend.status_code == 200, trend.text
    assert trend.json()["service_id"] == service["id"]
    assert trend.json()["points"] == []

    missing = client.get(f"{REL}/objectives/services/{uuid.uuid4()}/trend", headers=auth)
    assert missing.status_code == 404


# --- evidence --------------------------------------------------------------


def test_evidence_aggregates_and_filters(client, auth):
    service = create_service(client, auth, name="evidence-svc")
    _create_profile(client, auth, service["id"])
    finding = _create_finding(client, auth, service["id"])
    analysis = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "dependency_graph", "idempotency_key": _key()},
        headers=auth,
    )
    assert analysis.status_code == 201, analysis.text
    client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [service["id"]], "force": True},
        headers=_headers(auth, _key()),
    )

    evidence = client.get(f"{REL}/evidence", headers=auth)
    assert evidence.status_code == 200, evidence.text
    items = evidence.json()["items"]
    types = {item["entity_type"] for item in items}
    assert {"finding", "analysis", "score"} <= types
    assert any(item["entity_id"] == finding["id"] for item in items)

    findings_only = client.get(f"{REL}/evidence", params={"entity_type": "finding"}, headers=auth)
    assert findings_only.status_code == 200
    finding_items = findings_only.json()["items"]
    assert finding_items
    assert all(item["entity_type"] == "finding" for item in finding_items)

    by_service = client.get(
        f"{REL}/evidence", params={"entity_type": "finding", "service_id": service["id"]}, headers=auth
    )
    assert by_service.status_code == 200
    assert all(item["service_id"] == service["id"] for item in by_service.json()["items"])

    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    none_after = client.get(f"{REL}/evidence", params={"from": future}, headers=auth)
    assert none_after.status_code == 200
    assert none_after.json()["items"] == []
    assert none_after.json()["total"] == 0


# --- idempotency, pagination and audit contract -----------------------------


def test_idempotency_key_validation_and_normalization(client, auth):
    service = create_service(client, auth, name="idem-svc")

    no_key = client.post(f"{REL}/profiles", json=_profile_payload(service["id"]), headers=auth)
    assert no_key.status_code == 422, no_key.text
    assert no_key.json()["error"]["details"]["reason"] == "idempotency_key_required"

    bad_key = client.post(
        f"{REL}/profiles",
        json=_profile_payload(service["id"]),
        headers=_headers(auth, "bad key!"),
    )
    assert bad_key.status_code == 422, bad_key.text
    assert bad_key.json()["error"]["details"]["reason"] == "idempotency_key_invalid"

    no_finding_key = client.post(
        f"{REL}/findings", json=_finding_payload(service["id"]), headers=auth
    )
    assert no_finding_key.status_code == 422, no_finding_key.text
    assert no_finding_key.json()["error"]["details"]["reason"] == "idempotency_key_required"

    no_analysis_key = client.post(
        f"{REL}/analyses", json={"analysis_type": "dependency_graph"}, headers=auth
    )
    assert no_analysis_key.status_code == 422, no_analysis_key.text
    assert no_analysis_key.json()["error"]["details"]["reason"] == "idempotency_key_required"

    body_key = "idem-normalized-1"
    created = client.post(
        f"{REL}/profiles",
        json=_profile_payload(service["id"], idempotency_key=body_key),
        headers=auth,
    )
    assert created.status_code == 201, created.text
    profile_id = created.json()["id"]

    header_replay = client.post(
        f"{REL}/profiles",
        json=_profile_payload(service["id"]),
        headers=_headers(auth, body_key),
    )
    assert header_replay.status_code == 201, header_replay.text
    assert header_replay.headers.get("idempotent-replayed") == "true"
    assert header_replay.json()["id"] == profile_id

    finding = client.post(
        f"{REL}/findings",
        json=_finding_payload(service["id"]),
        headers=_headers(auth, _key()),
    )
    assert finding.status_code == 201, finding.text


def test_pagination_envelope(client, auth):
    first_service = create_service(client, auth, name="page-svc-a")
    second_service = create_service(client, auth, name="page-svc-b")
    first = _create_profile(client, auth, first_service["id"])
    second = _create_profile(client, auth, second_service["id"])

    page_one = client.get(f"{REL}/profiles", params={"limit": 1, "offset": 0}, headers=auth)
    assert page_one.status_code == 200, page_one.text
    body_one = page_one.json()
    assert body_one["total"] == 2
    assert body_one["limit"] == 1
    assert body_one["offset"] == 0
    assert len(body_one["items"]) == 1

    page_two = client.get(f"{REL}/profiles", params={"limit": 1, "offset": 1}, headers=auth)
    assert page_two.status_code == 200, page_two.text
    body_two = page_two.json()
    assert body_two["total"] == 2
    assert body_two["offset"] == 1
    assert len(body_two["items"]) == 1
    assert body_one["items"][0]["id"] != body_two["items"][0]["id"]
    assert {first["id"], second["id"]} == {body_one["items"][0]["id"], body_two["items"][0]["id"]}

    bad_limit = client.get(f"{REL}/profiles", params={"limit": 0}, headers=auth)
    assert bad_limit.status_code == 422


def test_reliability_mutations_write_security_audit_events(client, auth, db):
    from sqlalchemy import select

    from app.models.security import SecurityAuditEvent

    service = create_service(client, auth, name="audit-svc")
    profile = _create_profile(client, auth, service["id"])
    profile_id = profile["id"]

    updated = client.put(f"{REL}/profiles/{profile_id}", json=_update_payload(), headers=auth)
    assert updated.status_code == 200, updated.text

    finding = _create_finding(client, auth, service["id"], title="Audit finding")
    finding_id = finding["id"]
    acked = client.post(
        f"{REL}/findings/{finding_id}/acknowledge",
        json={"note": "triage"},
        headers=_headers(auth, _key()),
    )
    assert acked.status_code == 200, acked.text
    resolved = client.post(
        f"{REL}/findings/{finding_id}/resolve",
        json={"resolution_note": "fixed"},
        headers=_headers(auth, _key()),
    )
    assert resolved.status_code == 200, resolved.text

    incident = client.post(
        f"{API}/incidents",
        json={"title": "Audit incident", "summary": "context", "severity": "high"},
        headers=auth,
    )
    assert incident.status_code == 201, incident.text
    linked = client.post(
        f"{REL}/findings/{finding_id}/link-incident",
        json={"incident_id": incident.json()["id"]},
        headers=_headers(auth, _key()),
    )
    assert linked.status_code == 200, linked.text

    control = client.post(
        f"{REL}/services/{service['id']}/controls",
        json={"control_type": "timeout", "target_ref": "order-api", "observed_value": {"timeout_ms": 5000}},
        headers=_headers(auth, _key()),
    )
    assert control.status_code == 201, control.text
    computed = client.post(
        f"{REL}/scores/compute",
        json={"service_ids": [service["id"]], "force": True},
        headers=_headers(auth, _key()),
    )
    assert computed.status_code == 200, computed.text
    analysis = client.post(
        f"{REL}/analyses",
        json={"analysis_type": "dependency_graph", "idempotency_key": _key()},
        headers=auth,
    )
    assert analysis.status_code == 201, analysis.text

    deleted = client.delete(f"{REL}/profiles/{profile_id}", headers=auth)
    assert deleted.status_code == 204, deleted.text

    db.expire_all()
    event_types = set(db.scalars(select(SecurityAuditEvent.event_type)).all())
    expected = {
        "reliability.profile.created",
        "reliability.profile.updated",
        "reliability.profile.deleted",
        "reliability.finding.created",
        "reliability.finding.acknowledge_finding",
        "reliability.finding.resolve_finding",
        "reliability.finding.linked_incident",
        "reliability.control.upserted",
        "reliability.scores.computed",
        "reliability.analysis.run",
    }
    assert expected <= event_types, sorted(expected - event_types)


# --- route policy coverage --------------------------------------------------


def test_every_reliability_operation_has_policy_and_function_matches(client, auth):
    from app.main import app
    from app.security.route_policy import ROUTE_PERMISSIONS

    spec = app.openapi()
    expected = {
        ("post", "/analyses", "run_analysis"),
        ("get", "/analyses", "list_analyses"),
        ("get", "/analyses/{analysis_id}", "get_analysis"),
        ("get", "/services/{service_id}/controls", "list_service_controls"),
        ("post", "/services/{service_id}/controls", "upsert_service_control"),
        ("get", "/dependencies/blast-radius", "dependency_blast_radius"),
        ("get", "/dependencies/cascade", "dependency_cascade"),
        ("get", "/dependencies/failure-analysis", "dependency_failure_analysis"),
        ("get", "/dependencies/graph", "dependency_graph"),
        ("get", "/dr-plans", "list_dr_plans"),
        ("post", "/dr-plans", "create_dr_plan"),
        ("get", "/dr-plans/{plan_id}", "get_dr_plan"),
        ("put", "/dr-plans/{plan_id}", "update_dr_plan"),
        ("post", "/dr-plans/{plan_id}/approve", "approve_dr_plan"),
        ("get", "/dr-plans/{plan_id}/readiness", "dr_plan_readiness"),
        ("post", "/dr-plans/{plan_id}/retire", "retire_dr_plan"),
        ("post", "/dr-plans/{plan_id}/submit", "submit_dr_plan"),
        ("get", "/dr-plans/{plan_id}/versions", "list_dr_plan_versions"),
        ("get", "/drills", "list_drills"),
        ("post", "/drills", "create_drill"),
        ("get", "/drills/{drill_id}", "get_drill"),
        ("post", "/drills/{drill_id}/cancel", "cancel_drill"),
        ("post", "/drills/{drill_id}/complete", "complete_drill"),
        ("post", "/drills/{drill_id}/start", "start_drill"),
        ("get", "/evidence", "list_evidence"),
        ("get", "/findings", "list_findings"),
        ("post", "/findings", "create_finding"),
        ("get", "/findings/{finding_id}", "get_finding"),
        ("post", "/findings/{finding_id}/acknowledge", "acknowledge_finding"),
        ("post", "/findings/{finding_id}/link-incident", "link_finding_incident"),
        ("post", "/findings/{finding_id}/reopen", "reopen_finding"),
        ("post", "/findings/{finding_id}/resolve", "resolve_finding"),
        ("post", "/findings/{finding_id}/risk-accept", "risk_accept_finding"),
        ("get", "/objectives", "list_objectives"),
        ("get", "/objectives/services/{service_id}/trend", "objective_trend"),
        ("get", "/overview", "reliability_overview"),
        ("get", "/profiles", "list_profiles"),
        ("post", "/profiles", "create_profile"),
        ("get", "/profiles/{profile_id}", "get_profile"),
        ("put", "/profiles/{profile_id}", "update_profile"),
        ("delete", "/profiles/{profile_id}", "delete_profile"),
        ("get", "/profiles/{profile_id}/versions", "list_profile_versions"),
        ("get", "/recovery-executions", "list_recovery_executions"),
        ("post", "/recovery-executions", "create_recovery_execution"),
        ("get", "/recovery-executions/{execution_id}", "get_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/abort", "abort_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/approve", "approve_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/complete", "complete_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/pause", "pause_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/resume", "resume_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/start", "start_recovery_execution"),
        ("post", "/recovery-executions/{execution_id}/steps/{step_execution_id}/complete", "complete_recovery_step"),
        ("post", "/recovery-executions/{execution_id}/steps/{step_execution_id}/start", "start_recovery_step"),
        ("get", "/recovery-plans", "list_recovery_plans"),
        ("post", "/recovery-plans", "create_recovery_plan"),
        ("get", "/recovery-plans/{plan_id}", "get_recovery_plan"),
        ("put", "/recovery-plans/{plan_id}", "update_recovery_plan"),
        ("post", "/recovery-plans/{plan_id}/approve", "approve_recovery_plan"),
        ("post", "/recovery-plans/{plan_id}/retire", "retire_recovery_plan"),
        ("get", "/reports/posture", "posture_report"),
        ("get", "/scores", "list_scores"),
        ("post", "/scores/compute", "compute_scores"),
        ("get", "/scores/services/{service_id}/history", "score_history"),
        ("get", "/scores/services/{service_id}/latest", "latest_score"),
        ("get", "/services/{service_id}/reliability", "get_service_reliability"),
    }
    assert len(expected) == 65
    prefix = "/api/v1/reliability"
    registered = set()
    for path, methods in spec["paths"].items():
        if not path.startswith(prefix):
            continue
        rel = path[len(prefix) :]
        for method, operation in methods.items():
            name = operation["operationId"].rsplit("_api_v1", 1)[0]
            registered.add((method, rel, name))
    assert registered == expected
    for _, _, name in expected:
        assert f"reliability.{name}" in ROUTE_PERMISSIONS, name
