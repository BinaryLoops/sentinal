"""Milestone 16 P4: DR plans, drills, recovery plans and executions API tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.core.security import hash_password
from app.models.user import User
from tests.conftest import API, create_service

REL = f"{API}/reliability"
PASSWORD = "P4-Test-Passw0rd!"


def _approver(client, db) -> dict:
    email = f"p4-approver-{uuid.uuid4().hex[:8]}@sentinel.local"
    user = User(
        email=email,
        full_name="P4 Approver",
        hashed_password=hash_password(PASSWORD),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.commit()
    response = client.post(f"{API}/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _plan_payload(service_id: str, **overrides) -> dict:
    payload = {
        "name": f"checkout-dr-{uuid.uuid4().hex[:6]}",
        "description": "Regional failover",
        "recovery_pattern": "warm_standby",
        "primary_site": "eu-west-1a",
        "recovery_site": "eu-west-1b",
        "rto_minutes": 60,
        "rpo_minutes": 15,
        "activation_criteria": "primary site unavailable",
        "runbook_summary": "Fail over to standby",
        "owner": "Payments",
        "service_ids": [service_id],
    }
    payload.update(overrides)
    return payload


def _create_plan(client, auth, service_id: str, **overrides) -> dict:
    response = client.post(f"{REL}/dr-plans", json=_plan_payload(service_id, **overrides), headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def test_p4_routes_require_authentication(client):
    for path in (
        f"{REL}/dr-plans",
        f"{REL}/drills",
        f"{REL}/recovery-plans",
        f"{REL}/recovery-executions",
    ):
        response = client.get(path)
        assert response.status_code in (401, 403), (path, response.status_code)


def test_dr_plan_lifecycle_versions_and_readiness(client, auth, db):
    service = create_service(client, auth, name=f"dr-svc-{uuid.uuid4().hex[:6]}")
    plan = _create_plan(client, auth, service["id"])
    assert plan["status"] == "draft"
    assert plan["version"] == 1
    assert plan["services"][0]["service_id"] == service["id"]
    assert plan["readiness"]["level"] == "not_ready"
    assert any(g["finding_type"] == "dr_plan_not_approved" for g in plan["readiness"]["gaps"])

    duplicate = client.post(
        f"{REL}/dr-plans", json=_plan_payload(service["id"], name=plan["name"]), headers=auth
    )
    assert duplicate.status_code == 409, duplicate.text
    unknown_service = client.post(
        f"{REL}/dr-plans",
        json=_plan_payload(str(uuid.uuid4())),
        headers=auth,
    )
    assert unknown_service.status_code == 422, unknown_service.text

    stale = client.put(
        f"{REL}/dr-plans/{plan['id']}",
        json=_plan_payload(service["id"], name=plan["name"], expected_version=2),
        headers=auth,
    )
    assert stale.status_code == 409, stale.text
    updated = client.put(
        f"{REL}/dr-plans/{plan['id']}",
        json=_plan_payload(service["id"], name=plan["name"], expected_version=1, rto_minutes=45),
        headers=auth,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["rto_minutes"] == 45

    submitted = client.post(f"{REL}/dr-plans/{plan['id']}/submit", headers=auth)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "in_review"

    self_approval = client.post(f"{REL}/dr-plans/{plan['id']}/approve", json={}, headers=auth)
    assert self_approval.status_code == 409, self_approval.text
    approver = _approver(client, db)
    approved = client.post(
        f"{REL}/dr-plans/{plan['id']}/approve",
        json={"change_summary": "initial approval"},
        headers=approver,
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["approved_version_id"] is not None
    assert body["readiness"]["level"] in ("ready_with_gaps", "not_ready")
    onboarding = client.get(f"{REL}/dr-plans/{plan['id']}/readiness", headers=auth)
    assert onboarding.status_code == 200
    assert any(g["finding_type"] == "drill_missing" for g in onboarding.json()["gaps"])

    versions = client.get(f"{REL}/dr-plans/{plan['id']}/versions", headers=auth)
    assert versions.status_code == 200, versions.text
    assert versions.json()[0]["version"] == 1
    assert versions.json()[0]["snapshot"]["plan"]["name"] == plan["name"]

    retired = client.post(f"{REL}/dr-plans/{plan['id']}/retire", headers=auth)
    assert retired.status_code == 200, retired.text
    assert retired.json()["status"] == "retired"
    edit_retired = client.put(
        f"{REL}/dr-plans/{plan['id']}",
        json=_plan_payload(service["id"], expected_version=1, name=plan["name"]),
        headers=auth,
    )
    assert edit_retired.status_code == 409, edit_retired.text


def test_drill_lifecycle_cancel_and_validation(client, auth, db):
    service = create_service(client, auth, name=f"drill-svc-{uuid.uuid4().hex[:6]}")
    plan = _create_plan(client, auth, service["id"])
    missing_scenario = client.post(
        f"{REL}/drills",
        json={"drill_type": "failover_simulation", "title": "No scenario", "dr_plan_id": plan["id"]},
        headers=auth,
    )
    assert missing_scenario.status_code == 400, missing_scenario.text

    created = client.post(
        f"{REL}/drills",
        json={
            "drill_type": "tabletop",
            "title": "Quarterly tabletop",
            "dr_plan_id": plan["id"],
            "service_id": service["id"],
        },
        headers=auth,
    )
    assert created.status_code == 201, created.text
    drill = created.json()
    assert drill["status"] == "scheduled"
    started = client.post(f"{REL}/drills/{drill['id']}/start", headers=auth)
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "in_progress"
    again = client.post(f"{REL}/drills/{drill['id']}/start", headers=auth)
    assert again.status_code == 409, again.text

    now = datetime.now(timezone.utc)
    completed = client.post(
        f"{REL}/drills/{drill['id']}/complete",
        json={
            "status": "passed",
            "started_at": (now - timedelta(minutes=40)).isoformat(),
            "completed_at": now.isoformat(),
            "failure_declared_at": (now - timedelta(minutes=30)).isoformat(),
            "consistent_point_at": (now - timedelta(minutes=20)).isoformat(),
            "observations": "failover completed",
            "evidence": {"notes": "ok"},
        },
        headers=auth,
    )
    assert completed.status_code == 200, completed.text
    done = completed.json()
    assert done["status"] == "passed"
    assert done["rto_achieved_minutes"] == 30.0
    assert done["rpo_achieved_minutes"] == 20.0
    assert done["objective_met"] is False  # plan was never approved, no targets

    second = client.post(
        f"{REL}/drills",
        json={"drill_type": "restore_verification", "title": "Restore check"},
        headers=auth,
    )
    assert second.status_code == 201, second.text
    cancelled = client.post(
        f"{REL}/drills/{second.json()['id']}/cancel", json={"reason": "maintenance"}, headers=auth
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    listed = client.get(f"{REL}/drills", params={"dr_plan_id": plan["id"]}, headers=auth)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1


def _recovery_steps() -> list[dict]:
    return [
        {
            "step_order": 1,
            "name": "Declare disaster",
            "step_type": "manual_action",
            "depends_on": [],
            "expected_duration_minutes": 5,
        },
        {
            "step_order": 2,
            "name": "Restore database",
            "step_type": "verification",
            "depends_on": [1],
            "expected_duration_minutes": 20,
        },
        {
            "step_order": 3,
            "name": "Validate checkout",
            "step_type": "manual_action",
            "depends_on": [2],
            "expected_duration_minutes": 10,
        },
    ]


def _create_recovery_plan(client, auth, service_id=None, **overrides) -> dict:
    payload = {
        "name": f"recovery-{uuid.uuid4().hex[:6]}",
        "estimated_rpo_minutes": 15,
        "steps": _recovery_steps(),
    }
    if service_id:
        payload["service_id"] = service_id
    payload.update(overrides)
    response = client.post(f"{REL}/recovery-plans", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def test_recovery_plan_validation_and_approval(client, auth, db):
    duplicate_order = _recovery_steps()
    duplicate_order[1]["step_order"] = 1
    bad = client.post(
        f"{REL}/recovery-plans",
        json={"name": "bad", "estimated_rpo_minutes": 15, "steps": duplicate_order},
        headers=auth,
    )
    assert bad.status_code == 400, bad.text
    assert bad.json()["error"]["details"]["reason"] == "invalid_recovery_plan"

    cycle = _recovery_steps()
    cycle[0]["depends_on"] = [2]
    bad_cycle = client.post(
        f"{REL}/recovery-plans",
        json={"name": "cycle", "estimated_rpo_minutes": 15, "steps": cycle},
        headers=auth,
    )
    assert bad_cycle.status_code == 400, bad_cycle.text

    plan = _create_recovery_plan(client, auth)
    assert plan["status"] == "draft"
    assert plan["estimated_rto_minutes"] == 35
    assert len(plan["steps"]) == 3
    deps = {s["step_order"]: s["depends_on"] for s in plan["steps"]}
    assert deps[2] == [plan["steps"][0]["id"]]
    assert deps[3] == [plan["steps"][1]["id"]]

    self_approval = client.post(f"{REL}/recovery-plans/{plan['id']}/approve", headers=auth)
    assert self_approval.status_code == 409, self_approval.text
    approver = _approver(client, db)
    approved = client.post(f"{REL}/recovery-plans/{plan['id']}/approve", headers=approver)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    again = client.post(f"{REL}/recovery-plans/{plan['id']}/approve", headers=approver)
    assert again.status_code == 409, again.text


def test_recovery_execution_step_transitions(client, auth, db):
    service = create_service(client, auth, name=f"exec-svc-{uuid.uuid4().hex[:6]}")
    plan = _create_recovery_plan(client, auth, service["id"])
    approver = _approver(client, db)
    approved = client.post(f"{REL}/recovery-plans/{plan['id']}/approve", headers=approver)
    assert approved.status_code == 200, approved.text

    created = client.post(
        f"{REL}/recovery-executions",
        json={
            "recovery_plan_id": plan["id"],
            "mode": "guided_manual",
            "failure_declared_at": datetime.now(timezone.utc).isoformat(),
            "start": True,
        },
        headers=auth,
    )
    assert created.status_code == 201, created.text
    execution = created.json()
    assert execution["status"] == "in_progress"
    statuses = {s["step_order"]: s["status"] for s in execution["steps"]}
    assert statuses == {1: "ready", 2: "pending", 3: "pending"}

    step1, step2, step3 = sorted(execution["steps"], key=lambda s: s["step_order"])
    early = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step2['id']}/start", headers=auth
    )
    assert early.status_code == 409, early.text

    started = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step1['id']}/start", headers=auth
    )
    assert started.status_code == 200, started.text
    done1 = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step1['id']}/complete",
        json={"outcome": "success", "notes": "disaster declared"},
        headers=auth,
    )
    assert done1.status_code == 200, done1.text
    after1 = {s["step_order"]: s["status"] for s in done1.json()["steps"]}
    assert after1 == {1: "completed", 2: "ready", 3: "pending"}

    no_evidence = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step2['id']}/complete",
        json={"outcome": "success", "notes": "restored"},
        headers=auth,
    )
    assert no_evidence.status_code == 400, no_evidence.text
    done2 = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step2['id']}/complete",
        json={"outcome": "success", "notes": "restored", "evidence": {"row_counts": 12}},
        headers=auth,
    )
    assert done2.status_code == 200, done2.text
    assert {s["step_order"]: s["status"] for s in done2.json()["steps"]} == {
        1: "completed", 2: "completed", 3: "ready",
    }

    paused = client.post(f"{REL}/recovery-executions/{execution['id']}/pause", headers=auth)
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    resumed = client.post(f"{REL}/recovery-executions/{execution['id']}/resume", headers=auth)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "in_progress"

    done3 = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step3['id']}/complete",
        json={"outcome": "success", "notes": "validated", "evidence": {"checks": 3}},
        headers=auth,
    )
    assert done3.status_code == 200, done3.text
    assert done3.json()["status"] == "completed"
    assert done3.json()["objective_met"] is True

    missing = client.get(f"{REL}/recovery-executions/{uuid.uuid4()}", headers=auth)
    assert missing.status_code == 404, missing.text


def test_required_step_failure_marks_execution_failed_and_abort(client, auth, db):
    plan = _create_recovery_plan(client, auth)
    approver = _approver(client, db)
    assert client.post(f"{REL}/recovery-plans/{plan['id']}/approve", headers=approver).status_code == 200
    execution = client.post(
        f"{REL}/recovery-executions",
        json={"recovery_plan_id": plan["id"], "start": True},
        headers=auth,
    ).json()
    step1 = sorted(execution["steps"], key=lambda s: s["step_order"])[0]
    assert client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step1['id']}/start", headers=auth
    ).status_code == 200
    failed = client.post(
        f"{REL}/recovery-executions/{execution['id']}/steps/{step1['id']}/complete",
        json={"outcome": "failure", "notes": "runbook could not be executed"},
        headers=auth,
    )
    assert failed.status_code == 200, failed.text
    body = failed.json()
    assert body["status"] == "failed"
    statuses = {s["step_order"]: s["status"] for s in body["steps"]}
    assert statuses[1] == "failed"
    assert statuses[2] == "blocked"
    assert statuses[3] == "blocked"

    other = client.post(
        f"{REL}/recovery-executions",
        json={"recovery_plan_id": plan["id"], "start": True},
        headers=auth,
    )
    assert other.status_code == 201, other.text
    aborted = client.post(
        f"{REL}/recovery-executions/{other.json()['id']}/abort",
        json={"reason": "false alarm"},
        headers=auth,
    )
    assert aborted.status_code == 200, aborted.text
    assert aborted.json()["status"] == "aborted"
    assert aborted.json()["abort_reason"] == "false alarm"
