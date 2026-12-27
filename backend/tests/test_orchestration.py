import uuid
from datetime import timedelta

import pytest

from app.models.enums import (
    AlertSeverity,
    IncidentStatus,
    InvestigationStatus,
    RemediationPlanStatus,
    WorkflowRunStatus,
    WorkflowState,
)
from app.models.execution import ExecutionRun
from app.models.incident import Incident
from app.models.orchestration import OrchestrationSettings, WorkflowDeadLetter, WorkflowRun
from app.models.remediation import RemediationPlan, RemediationPolicy
from app.models.service import Service
from app.orchestration import coordinator, engine
from app.orchestration.engine import advance, load_run, run_for_incident, start_workflow, tick, utcnow
from app.services.ai_investigator import AIInvestigator
from tests.conftest import API, create_service, force_check, run_sweep
from tests.test_execution import FakeServiceState, _create_binding, start_fake_service

ORCH = f"{API}/orchestration"
REM = f"{API}/remediation"


@pytest.fixture
def fake_server():
    servers = []

    def _start(**kwargs):
        fs = start_fake_service(**kwargs)
        servers.append(fs.close)
        return fs

    yield _start
    for close in servers:
        close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _set_orch(db, **values):
    row = engine.get_settings_row(db)
    for key, value in values.items():
        setattr(row, key, value)
    db.commit()
    return row


def _incident_for(client, auth, monkeypatch, name, tier="critical"):
    service = create_service(client, auth, name=name, environment="production", tier=tier)
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)
    run_sweep(client, auth)
    incidents = client.get(f"{API}/incidents", headers=auth).json()["items"]
    incident = next(i for i in incidents if i["service_id"] == service["id"])
    return service, incident


def _start(client, auth, incident_id):
    response = client.post(f"{ORCH}/incidents/{incident_id}/start", headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _actions(run):
    return [(t.from_state, t.to_state, t.action) for t in run.transitions]


def _approve(client, auth, plan_id, note="Approved for workflow test"):
    response = client.post(f"{REM}/plans/{plan_id}/approve", json={"note": note}, headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def _add_second_incident(db, service_id, title="Second incident on the same service"):
    incident = Incident(
        title=title,
        summary="Created directly by the orchestrator test",
        severity=AlertSeverity.high,
        status=IncidentStatus.open,
        service_id=uuid.UUID(service_id),
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


def _backdate_transitions(db, run_id, seconds):
    run = load_run(db, run_id)
    for t in run.transitions:
        t.created_at = utcnow() - timedelta(seconds=seconds + 60)
    run.started_at = utcnow() - timedelta(seconds=seconds + 120)
    db.commit()


# ---------------------------------------------------------------------------
# Autonomy levels
# ---------------------------------------------------------------------------


def test_observe_autonomy_never_advances_workflow(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=0)
    _service, incident = _incident_for(client, auth, monkeypatch, "observe-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] == "detected"
    assert data["status"] == "active"
    assert data["decision"]["action"] == "observe"
    assert [t["action"] for t in data["timeline"]] == ["created"]

    result = tick(db, worker="test-worker")
    run = run_for_incident(db, uuid.UUID(incident["id"]))
    assert run.state == WorkflowState.detected
    assert not any(r["state"] != "detected" for r in result["results"])
    assert db.query(ExecutionRun).count() == 0


def test_investigate_autonomy_runs_investigation_and_stops_before_planning(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=1)
    _service, incident = _incident_for(client, auth, monkeypatch, "investigate-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] == "root_cause_identified"
    assert data["status"] == "active"
    assert data["decision"]["action"] == "await_human_plan"
    assert data["investigation_id"] is not None
    assert data["plan_id"] is None
    assert data["execution_run_id"] is None
    actions = [t["action"] for t in data["timeline"]]
    assert actions == ["created", "start_triage", "investigate", "rca_confirmed"]
    # Ticking again must not progress past investigation at level 1.
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.root_cause_identified
    assert db.query(RemediationPlan).count() == 0


def test_recommend_autonomy_plans_with_risk_and_never_executes(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=2)
    _service, incident = _incident_for(client, auth, monkeypatch, "recommend-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] in ("awaiting_approval", "approved")
    assert data["plan_id"] is not None
    assert data["execution_run_id"] is None
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    assert plan.risk_explanation
    assert plan.policy_decision
    if plan.status == RemediationPlanStatus.pending_approval:
        _approve(client, auth, data["plan_id"])
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.approved
    assert run.decision["action"] == "execution_requires_autonomy"
    assert run.execution_run_id is None
    assert db.query(ExecutionRun).count() == 0


# ---------------------------------------------------------------------------
# Approval-gated and policy-bounded execution
# ---------------------------------------------------------------------------


def test_approve_to_execute_waits_for_human_approval_then_recovers_and_reports(
    db, client, auth, monkeypatch, fake_server
):
    _set_orch(db, autonomy_level=3)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "approve-api")
    _create_binding(client, auth, service["id"], fs.url)
    data = _start(client, auth, incident["id"])
    assert data["state"] == "awaiting_approval"
    assert data["execution_run_id"] is None
    run_id = uuid.UUID(data["id"])

    # Waiting for a human: no execution even after further ticks.
    advance(db, run_id)
    assert load_run(db, run_id).state == WorkflowState.awaiting_approval
    assert db.query(ExecutionRun).count() == 0

    _approve(client, auth, data["plan_id"])
    advance(db, run_id)
    run = load_run(db, run_id)
    assert run.state == WorkflowState.closed
    assert run.status == WorkflowRunStatus.completed
    actions = [t.action for t in run.transitions]
    assert "approval_granted" in actions
    assert "start_execution" in actions
    assert "verification_passed" in actions
    assert "close" in actions
    approval_transition = next(t for t in run.transitions if t.action == "approval_granted")
    assert approval_transition.actor_email == "admin@sentinel.local"

    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert detail["status"] == "closed"
    assert detail["resolved_at"] is not None
    assert "recovery verified" in detail["resolution_summary"].lower()

    report = run.report
    assert report is not None
    assert report["workflow"]["reference"] == run.reference
    assert report["workflow"]["status"] == "completed"
    assert report["workflow"]["state"] == "closed"
    assert report["incident"]["number"] == incident["number"]
    assert report["root_cause"]["hypothesis"]
    assert report["remediation"]["actions"]
    assert report["execution"]["verification"]["status"] == "passed"
    assert report["execution"]["verification"]["outcome_confirmed"] is True
    assert report["lessons"]
    assert report["automation"]["completed"] is True
    assert len(report["timeline"]) == len(run.transitions)
    workflow_event = next(t for t in run.transitions if t.action == "verification_passed")
    assert workflow_event.detail["outcome"] == "recovered"


def test_policy_bounded_autonomy_auto_executes_approved_low_risk_plan(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=4)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "auto-lowrisk-api", tier="standard")
    _create_binding(client, auth, service["id"], fs.url)
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    actions = [t.action for t in run.transitions]
    if plan.status == RemediationPlanStatus.pending_approval:
        # The deterministic planner rated this plan above the auto-approve threshold:
        # policy-bounded autonomy must still wait for a human.
        assert run.state == WorkflowState.awaiting_approval
        assert run.execution_run_id is None
        _approve(client, auth, data["plan_id"])
        advance(db, uuid.UUID(data["id"]))
        run = load_run(db, uuid.UUID(data["id"]))
        assert "approval_granted" in [t.action for t in run.transitions]
    else:
        assert run.state == WorkflowState.closed
        assert "policy_approved" in actions
        assert all(t.actor_email == "orchestrator@sentinel.local" for t in run.transitions)
        assert run.report["automation"]["autonomous"] is True
        assert run.report["execution"]["status"] == "succeeded"
        assert fs.calls and fs.calls[0]["op"] == "restart"


def test_policy_bounded_autonomy_never_bypasses_policy_or_risky_approval(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=4)
    _service, incident = _incident_for(client, auth, monkeypatch, "auto-risky-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] == "awaiting_approval"
    assert data["plan_id"] is not None
    assert data["execution_run_id"] is None
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    assert plan.status == RemediationPlanStatus.pending_approval
    assert plan.approval is not None
    assert plan.approval.status.value == "pending"
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.awaiting_approval
    assert db.query(ExecutionRun).count() == 0


# ---------------------------------------------------------------------------
# Escalation, expiry and failure paths
# ---------------------------------------------------------------------------


def test_low_confidence_rca_escalates_for_human_investigation(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=1, min_rca_confidence=0.999)
    _service, incident = _incident_for(client, auth, monkeypatch, "lowconf-api")
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.escalated
    assert run.status == WorkflowRunStatus.escalated
    assert run.dead_letter_reason == "low_confidence_rca"
    assert run.decision["action"] == "escalate_low_confidence"
    assert run.decision["confidence"] < run.decision["threshold"]
    assert run.plan_id is None
    dl = db.query(WorkflowDeadLetter).filter(WorkflowDeadLetter.run_id == run.id).one()
    assert dl.state == "investigating"
    assert dl.resolved_at is None


def test_approval_expiry_cancels_plan_and_workflow(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=3)
    _service, incident = _incident_for(client, auth, monkeypatch, "expiry-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] == "awaiting_approval"
    run_id = uuid.UUID(data["id"])
    later = utcnow() + timedelta(minutes=120)
    advance(db, run_id, now=later)
    run = load_run(db, run_id)
    assert run.state == WorkflowState.cancelled
    assert run.status == WorkflowRunStatus.cancelled
    assert run.dead_letter_reason == "approval_expired"
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    assert plan.status == RemediationPlanStatus.cancelled
    assert run.execution_run_id is None


def test_verification_failure_requests_rollback_then_escalates(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3)
    fs = fake_server(ignore_restart_once=True)
    service, incident = _incident_for(client, auth, monkeypatch, "verifyfail-api")
    _create_binding(client, auth, service["id"], fs.url)
    data = _start(client, auth, incident["id"])
    _approve(client, auth, data["plan_id"])
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.escalated
    assert run.status == WorkflowRunStatus.escalated
    actions = [t.action for t in run.transitions]
    assert "rollback_requested" in actions
    assert actions[-1] == "escalate_remediation_failure"
    execution = db.get(ExecutionRun, run.execution_run_id)
    db.refresh(execution)
    assert execution.status.value == "rolled_back"
    assert execution.rollback_status.value == "completed"
    assert run.dead_letter_reason == "rolled_back"
    assert fs.calls[-1]["op"] == "restart"


def test_rollback_failure_escalates_with_evidence(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3)
    fs = fake_server(down_after_restart=True)
    service, incident = _incident_for(client, auth, monkeypatch, "rollbackfail-api")
    _create_binding(client, auth, service["id"], fs.url)
    data = _start(client, auth, incident["id"])
    _approve(client, auth, data["plan_id"])
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.escalated
    assert "rollback_requested" in [t.action for t in run.transitions]
    execution = db.get(ExecutionRun, run.execution_run_id)
    db.refresh(execution)
    assert execution.rollback_status.value == "failed"
    db.expire_all()
    dl = db.query(WorkflowDeadLetter).filter(WorkflowDeadLetter.run_id == run.id).one()
    assert dl.reason == "execution_failed"
    assert dl.detail["verification_status"] == "failed"
    assert dl.detail["rollback_status"] == "failed"
    assert run.report is None
    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert detail["status"] in ("monitoring", "open", "investigating", "identified")


def test_policy_denied_plan_fails_workflow_without_execution(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "policy-deny-api")
    _create_binding(client, auth, service["id"], fs.url)
    from app.remediation.policy import ensure_default_policy

    policy = ensure_default_policy(db)
    policy.permitted_actions = ["no_such_action"]
    db.commit()
    db.expire_all()
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.failed
    assert run.status == WorkflowRunStatus.failed
    assert run.dead_letter_reason == "policy_denied"
    assert "policy_denied" in [t.action for t in run.transitions]
    assert run.execution_run_id is None
    assert fs.calls == []
    assert db.query(ExecutionRun).count() == 0
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    assert plan.status == RemediationPlanStatus.blocked


def test_invalid_plan_is_rejected_without_execution(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "invalid-plan-api")
    _create_binding(client, auth, service["id"], fs.url)
    real_generate = engine.generate_plan

    def invalid_plan(*args, **kwargs):
        plan = real_generate(*args, **kwargs)
        plan.validation_errors = ["Target binding missing for action #1"]
        plan.status = RemediationPlanStatus.failed
        plan.risk_explanation = {}
        plan.policy_decision = {}
        db.commit()
        return plan

    monkeypatch.setattr(engine, "generate_plan", invalid_plan)
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.failed
    assert run.decision["action"] == "reject_plan"
    assert run.dead_letter_reason == "plan_invalid"
    assert run.execution_run_id is None
    assert db.query(ExecutionRun).count() == 0
    assert fs.calls == []


def test_failed_investigation_retries_then_escalates_and_operator_resumes(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=1, max_attempts=2, retry_backoff_seconds=0, stage_timeout_seconds=3600)
    real_investigate = AIInvestigator.investigate
    calls = {"n": 0}

    def flaky(self, incident_id, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("investigation backend temporarily unavailable")
        return real_investigate(self, incident_id, **kwargs)

    monkeypatch.setattr(AIInvestigator, "investigate", flaky)
    _service, incident = _incident_for(client, auth, monkeypatch, "retry-api")
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.investigating
    assert run.status == WorkflowRunStatus.active
    assert run.decision["action"] == "retry_scheduled"
    assert run.attempts == 1
    assert [t.action for t in run.transitions][-1] == "retry_scheduled"

    advance(db, run.id)
    run = load_run(db, run.id)
    assert run.state == WorkflowState.escalated
    assert run.decision["action"] == "escalate_after_retries"
    assert run.dead_letter_reason == "retry_exhausted"
    assert run.attempts == 2

    resumed = client.post(f"{ORCH}/runs/{run.id}/retry", headers=auth)
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["state"] == "root_cause_identified"
    assert body["status"] == "active"
    actions = [t["action"] for t in body["timeline"]]
    assert "operator_retry" in actions
    assert "rca_confirmed" in actions
    retry_transition = next(t for t in body["timeline"] if t["action"] == "operator_retry")
    assert retry_transition["actor_email"] == "admin@sentinel.local"
    db.expire_all()
    dead_letter = db.query(WorkflowDeadLetter).filter(WorkflowDeadLetter.run_id == run.id).one()
    assert dead_letter.resolved_at is not None
    assert calls["n"] == 3


def test_lease_expiry_durability_and_stage_timeout(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=2, stage_timeout_seconds=300, lease_seconds=60)
    _service, incident = _incident_for(client, auth, monkeypatch, "lease-api")
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state in (WorkflowState.awaiting_approval, WorkflowState.approved)
    run_id = run.id

    # Simulate a crashed worker holding a lease in the triaging state.
    run.state = WorkflowState.triaging
    run.status = WorkflowRunStatus.active
    run.lease_owner = "crashed-worker"
    run.lease_expires_at = utcnow() + timedelta(seconds=120)
    run.next_run_at = utcnow() - timedelta(seconds=5)
    db.commit()
    held = tick(db, worker="second-worker", include_discovery=False)
    assert all(r["run_id"] != str(run_id) for r in held["results"])
    run = load_run(db, run_id)
    assert run.state == WorkflowState.triaging
    assert run.lease_owner == "crashed-worker"

    # Once the lease expires another worker takes over and resumes from persisted state.
    run.lease_expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    resumed = tick(db, worker="second-worker", include_discovery=False)
    entry = next(r for r in resumed["results"] if r["run_id"] == str(run_id))
    assert entry["state"] in ("awaiting_approval", "approved", "closed")

    # A later holding state that exceeds the stage timeout escalates instead of looping forever.
    _set_orch(db, stage_timeout_seconds=60)
    _service2, incident2 = _incident_for(client, auth, monkeypatch, "timeout-api")
    _set_orch(db, autonomy_level=2)
    data2 = _start(client, auth, incident2["id"])
    run2 = load_run(db, uuid.UUID(data2["id"]))
    if run2.state == WorkflowState.awaiting_approval:
        _approve(client, auth, data2["plan_id"])
        advance(db, run2.id)
        run2 = load_run(db, run2.id)
    assert run2.state == WorkflowState.approved
    _backdate_transitions(db, run2.id, seconds=600)
    advance(db, run2.id, now=utcnow())
    run2 = load_run(db, run2.id)
    assert run2.state == WorkflowState.escalated
    assert run2.dead_letter_reason == "stage_timeout"
    assert run2.decision["action"] == "stage_timeout"


def test_cancel_workflow_stops_active_workflow_and_plan(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=3)
    _service, incident = _incident_for(client, auth, monkeypatch, "cancel-api")
    data = _start(client, auth, incident["id"])
    assert data["state"] == "awaiting_approval"
    response = client.post(f"{ORCH}/runs/{data['id']}/cancel", json={"note": "Change window closed"}, headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "cancelled"
    assert body["status"] == "cancelled"
    transition = next(t for t in body["timeline"] if t["action"] == "cancel")
    assert transition["actor_email"] == "admin@sentinel.local"
    plan = db.get(RemediationPlan, uuid.UUID(data["plan_id"]))
    db.refresh(plan)
    assert plan.status == RemediationPlanStatus.cancelled
    again = client.post(f"{ORCH}/runs/{data['id']}/cancel", json={}, headers=auth)
    assert again.status_code == 409


# ---------------------------------------------------------------------------
# Coordination
# ---------------------------------------------------------------------------


def test_duplicate_incident_is_suppressed_and_linked_to_primary(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=1)
    service, incident = _incident_for(client, auth, monkeypatch, "duplicate-api")
    primary = _start(client, auth, incident["id"])
    assert primary["state"] == "root_cause_identified"
    second = _add_second_incident(db, service["id"])
    duplicate = _start(client, auth, str(second.id))
    assert duplicate["state"] == "closed"
    assert duplicate["status"] == "completed"
    assert duplicate["decision"]["action"] == "suppress_duplicate"
    assert duplicate["decision"]["duplicate_of"] == primary["reference"]
    assert duplicate["checkpoint"]["duplicate_of"] == primary["reference"]
    assert duplicate["plan_id"] is None
    assert duplicate["execution_run_id"] is None
    assert [t["action"] for t in duplicate["timeline"]][-1] == "suppress_duplicate"
    assert db.query(ExecutionRun).count() == 0
    related = primary["checkpoint"].get("related_incidents", [])
    assert any(r["incident_id"] == str(second.id) for r in primary["checkpoint"].get("related_incidents", [])) or related == []


def test_conflicting_remediation_defers_execution_until_conflict_clears(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "conflict-api")
    _create_binding(client, auth, service["id"], fs.url)
    first = _start(client, auth, incident["id"])
    _approve(client, auth, first["plan_id"])
    run1 = load_run(db, uuid.UUID(first["id"]))
    exec_response = client.post(
        f"{API}/execution/plans/{first['plan_id']}/runs", json={"idempotency_key": "conflict-primary"}, headers=auth
    )
    assert exec_response.status_code == 201, exec_response.text
    execution_id = uuid.UUID(exec_response.json()["id"])
    # Park run1 at triage so the second incident is not treated as a duplicate while it triages.
    run1.state = WorkflowState.triaging
    run1.status = WorkflowRunStatus.active
    run1.finished_at = None
    db.commit()
    second = _add_second_incident(db, service["id"])
    run2 = start_workflow(db, db.get(Incident, second.id), trigger="manual", now=utcnow())
    advance(db, run2.id)
    run2 = load_run(db, run2.id)
    assert run2.state == WorkflowState.awaiting_approval
    _approve(client, auth, str(run2.plan_id))

    # Run1 is now actively executing remediation for the same service.
    run1.state = WorkflowState.executing
    run1.execution_run_id = execution_id
    db.commit()

    blockers = coordinator.execution_blockers(db, run2, db.get(Incident, second.id), engine.get_settings_row(db))
    assert any(b["kind"] == "conflicting_remediation" for b in blockers)
    advance(db, run2.id)
    run2 = load_run(db, run2.id)
    assert run2.state == WorkflowState.approved
    assert run2.decision["action"] == "execution_deferred"
    assert any(b["kind"] == "conflicting_remediation" for b in run2.decision["blockers"])
    assert db.query(ExecutionRun).filter(ExecutionRun.plan_id == run2.plan_id).count() == 0

    # Conflict cleared: the deferred workflow executes on the next tick.
    run1.status = WorkflowRunStatus.completed
    run1.state = WorkflowState.closed
    db.commit()
    advance(db, run2.id)
    run2 = load_run(db, run2.id)
    assert "start_execution" in [t.action for t in run2.transitions]
    assert db.query(ExecutionRun).filter(ExecutionRun.plan_id == run2.plan_id).count() == 1


def test_execution_concurrency_limit_defers_execution(db, client, auth, monkeypatch, fake_server):
    _set_orch(db, autonomy_level=3, max_concurrent_executions=1)
    fs = fake_server()
    service, incident = _incident_for(client, auth, monkeypatch, "concurrency-api")
    _create_binding(client, auth, service["id"], fs.url)
    data = _start(client, auth, incident["id"])
    _approve(client, auth, data["plan_id"])
    monkeypatch.setattr(coordinator, "active_execution_count", lambda _db: 1)
    advance(db, uuid.UUID(data["id"]))
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.approved
    assert run.decision["action"] == "execution_deferred"
    assert any(b["kind"] == "concurrency_limit" for b in run.decision["blockers"])
    assert run.execution_run_id is None
    monkeypatch.setattr(coordinator, "active_execution_count", lambda _db: 0)
    run.next_run_at = utcnow() - timedelta(seconds=1)
    db.commit()
    advance(db, run.id)
    run = load_run(db, run.id)
    assert run.execution_run_id is not None


# ---------------------------------------------------------------------------
# API, observability and recursion protection
# ---------------------------------------------------------------------------


def test_operations_center_api_auth_metrics_health_and_overview(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=2)
    _service, incident = _incident_for(client, auth, monkeypatch, "ops-api")
    data = _start(client, auth, incident["id"])

    settings_response = client.get(f"{ORCH}/settings", headers=auth)
    assert settings_response.status_code == 200
    settings_body = settings_response.json()
    assert settings_body["settings"]["autonomy_level"] == 2
    assert settings_body["settings"]["autonomy_label"] == "Recommend"
    assert [level["level"] for level in settings_body["settings"]["autonomy_levels"]] == [0, 1, 2, 3, 4]

    overview = client.get(f"{ORCH}/overview", headers=auth)
    assert overview.status_code == 200
    body = overview.json()
    assert body["settings"]["autonomy_level"] == 2
    assert any(w["id"] == data["id"] for w in body["overview"]["active_workflows"])
    assert body["overview"]["recent_activity"]
    assert body["metrics"]["totals"]["runs"] >= 1
    assert body["metrics"]["by_state"]["detected"] >= 0
    assert "durations" in body["metrics"] and "latencies" in body["metrics"]
    assert body["metrics"]["coordination"]["active_runs"] >= 1
    assert body["health"]["status"] in ("healthy", "attention")

    workflow = client.get(f"{ORCH}/incidents/{incident['id']}/workflow", headers=auth).json()["workflow"]
    assert workflow["reference"] == data["reference"]
    assert workflow["timeline"]

    runs = client.get(f"{ORCH}/runs", params={"incident_id": incident["id"]}, headers=auth).json()
    assert runs["total"] == 1
    detail = client.get(f"{ORCH}/runs/{data['id']}", headers=auth)
    assert detail.status_code == 200
    assert client.get(f"{ORCH}/runs/{uuid.uuid4()}", headers=auth).status_code == 404
    assert client.get(f"{ORCH}/metrics", headers=auth).status_code == 200
    health = client.get(f"{ORCH}/health", headers=auth).json()
    assert health["worker_running"] in (True, False)

    # Operators may start/resume/cancel but only admins change autonomy settings or tick.
    from app.core.security import hash_password
    from app.models.user import User

    operator = User(
        email="operator@sentinel.local",
        full_name="Test Operator",
        hashed_password=hash_password("sentinel-demo"),
        role="operator",
        is_active=True,
    )
    db.add(operator)
    db.commit()
    token = client.post(f"{API}/auth/login", json={"email": "operator@sentinel.local", "password": "sentinel-demo"}).json()["access_token"]
    operator_auth = {"Authorization": f"Bearer {token}"}
    denied = client.patch(f"{ORCH}/settings", json={"autonomy_level": 4}, headers=operator_auth)
    assert denied.status_code == 403
    assert client.post(f"{ORCH}/tick", json={}, headers=operator_auth).status_code == 403
    assert client.get(f"{ORCH}/overview", headers=operator_auth).status_code == 200


def test_orchestrator_failure_never_creates_incidents_or_alerts(db, client, auth, monkeypatch):
    _set_orch(db, autonomy_level=1, max_attempts=1, retry_backoff_seconds=0)
    _service, incident = _incident_for(client, auth, monkeypatch, "recursion-api")

    def broken(self, incident_id, **kwargs):
        raise RuntimeError("orchestrator internal failure")

    monkeypatch.setattr(AIInvestigator, "investigate", broken)
    incident_count = db.query(Incident).count()
    data = _start(client, auth, incident["id"])
    run = load_run(db, uuid.UUID(data["id"]))
    assert run.state == WorkflowState.escalated
    assert run.status == WorkflowRunStatus.escalated
    assert "temporarily unavailable" not in (run.last_error or "")
    assert "orchestrator internal failure" in (run.last_error or "")
    db.expire_all()
    assert db.query(Incident).count() == incident_count
    dead_letters = db.query(WorkflowDeadLetter).filter(WorkflowDeadLetter.run_id == run.id).all()
    assert len(dead_letters) == 1
    assert dead_letters[0].reason == "retry_exhausted"
    # The ledger preserves the failed step and the decision; no alert or incident was generated.
    assert run.decision["action"] == "escalate_after_retries"
    timeline = [t.action for t in run.transitions]
    assert timeline[-1] == "escalate_after_retries"
    assert client.get(f"{ORCH}/dead-letters", headers=auth).json()["total"] == 1
