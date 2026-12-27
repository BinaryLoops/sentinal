import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import hash_password
from app.models.enums import InvestigationStatus, RemediationActionType
from app.models.intelligence import Investigation
from app.models.remediation import RemediationExecution, RemediationPlan
from app.models.user import User
from app.remediation import adapters as adapter_module
from app.remediation import service as remediation_service
from app.remediation.catalog import validate_action
from app.services.ai_investigator import LLMUnavailable
from tests.conftest import API, create_service, force_check, run_sweep

REM = f"{API}/remediation"


class FakeLLM:
    provider = "fake"
    model = "fake-model"

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if self.error:
            raise self.error
        if isinstance(self.response, str):
            return self.response
        return json.dumps(self.response)


def _create_user(db, email: str, role: str, password: str = "sentinel-demo") -> User:
    user = User(
        email=email,
        full_name=f"Test {role.title()}",
        hashed_password=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str, password: str = "sentinel-demo") -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _outage_incident(client, auth, monkeypatch, name="checkout-api", environment="production", tier="critical"):
    service = create_service(client, auth, name=name, environment=environment, tier=tier)
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)
    run_sweep(client, auth)
    incidents = client.get(f"{API}/incidents", headers=auth).json()["items"]
    incident = next(i for i in incidents if i["service_id"] == service["id"])
    return service, incident


def _generate(client, auth, incident_id, **body):
    return client.post(f"{REM}/incidents/{incident_id}/plans", json=body, headers=auth)


def _add_investigation(db, incident_id: str, category: str, hypothesis: str, confidence: float = 0.9):
    investigation = Investigation(
        incident_id=uuid.UUID(str(incident_id)),
        trigger="manual",
        status=InvestigationStatus.completed,
        provider="deterministic",
        summary="Test investigation",
        likely_root_cause=hypothesis,
        confidence=confidence,
        hypotheses=[
            {
                "id": "h1",
                "hypothesis": hypothesis,
                "category": category,
                "confidence": confidence,
                "affected_components": [],
                "supporting_evidence_ids": [],
                "rationale": hypothesis,
            }
        ],
        evidence=[],
        recommendations=[],
        missing_information=[],
        limitations=[],
        knowledge_references=[],
        knowledge_used=False,
        duration_ms=1,
    )
    db.add(investigation)
    db.commit()
    return investigation


# ---- Catalogs and validation security --------------------------------------


def test_action_catalog_rejects_arbitrary_commands_and_unknown_parameters(db, client, auth, admin):
    service = create_service(client, auth, name="catalog-api", environment="development", tier="standard")

    command = validate_action(
        db,
        {
            "action_type": "restart_service",
            "target": {"kind": "service", "id": service["id"]},
            "command": "rm -rf /",
        },
    )
    assert command["valid"] is False
    assert any(e["code"] == "action.forbidden_field" for e in command["errors"])

    shell = validate_action(
        db,
        {
            "action_type": "clear_temp_cache",
            "target": {"kind": "service", "id": service["id"]},
            "parameters": {"cache_name": "cache; rm -rf /", "scope": "temporary"},
        },
    )
    assert shell["valid"] is False
    assert any(e["code"] == "parameters.unsafe" for e in shell["errors"])

    unknown_param = validate_action(
        db,
        {
            "action_type": "restart_service",
            "target": {"kind": "service", "id": service["id"]},
            "parameters": {"script": "reboot"},
        },
    )
    assert unknown_param["valid"] is False
    assert any(e["code"] == "parameters.unknown" for e in unknown_param["errors"])

    unsupported = validate_action(
        db,
        {"action_type": "delete_database", "target": {"kind": "service", "id": service["id"]}},
    )
    assert unsupported["valid"] is False
    assert unsupported["errors"][0]["code"] == "action.unsupported"

    missing_target = validate_action(
        db,
        {"action_type": "restart_service", "target": {"kind": "service", "name": "does-not-exist"}},
    )
    assert missing_target["valid"] is False
    assert missing_target["errors"][0]["code"] == "target.not_found"

    good = validate_action(
        db,
        {
            "action_type": "restart_service",
            "target": {"kind": "service", "id": service["id"]},
            "parameters": {"graceful": True, "drain_seconds": 5},
        },
    )
    assert good["valid"] is True
    assert good["parameters"] == {"graceful": True, "drain_seconds": 5}

    catalog = client.get(f"{REM}/actions", headers=auth).json()
    assert {item["action_type"] for item in catalog} == {a.value for a in RemediationActionType}


# ---- Plan generation, risk and policy ---------------------------------------


def test_generate_plan_evaluates_risk_and_requires_approval_for_production(client, auth, monkeypatch):
    service, incident = _outage_incident(client, auth, monkeypatch)

    response = _generate(client, auth, incident["id"])
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["reference"].startswith("REM-")
    assert plan["source"] == "deterministic"
    assert plan["status"] == "pending_approval"
    assert plan["risk_level"] in ("high", "critical")
    assert plan["actions"], "expected a deterministic action from the availability hypothesis"
    action = plan["actions"][0]
    assert action["action_type"] == "restart_service"
    assert action["target_id"] == service["id"]
    assert action["target_name"] == "catalog-api" or action["target_name"] == "checkout-api"
    assert action["parameters"] == {"graceful": True, "drain_seconds": 10}

    factors = {f["factor"]: f["points"] for f in action["risk_explanation"]["factors"]}
    assert factors["environment"] == 25
    assert factors["service_tier"] == 20
    assert plan["risk_explanation"]["actions"]
    assert plan["risk_explanation"]["bands"]["high"] == "50-74"

    decision = plan["policy_decision"]
    assert decision["decision"] == "require_approval"
    assert decision["approval_required"] is True
    assert any(r["code"] == "approval.required" for r in decision["reasons"])
    assert {c["rule"] for c in decision["checks"]} >= {
        "permitted_actions",
        "restricted_resources",
        "allowed_environments",
        "max_risk_level",
        "approval_requirement",
        "max_operations_per_incident",
    }
    assert plan["approval"]["status"] == "pending"
    assert plan["approval"]["requested_action"]["actions"][0]["action_type"] == "restart_service"
    assert plan["rollback_strategy"]["steps"]
    assert plan["verification_strategy"]
    assert plan["preconditions"] and plan["expected_outcomes"]
    assert len(plan["evidence_refs"]) >= 1
    assert plan["expires_at"]

    audit = client.get(f"{REM}/plans/{plan['id']}/audit", headers=auth).json()
    assert {"plan.created", "policy.evaluated"} <= {entry["action"] for entry in audit}


def test_low_risk_development_action_is_auto_allowed_but_still_executes_on_request(client, auth, monkeypatch):
    service, incident = _outage_incident(client, auth, monkeypatch, name="dev-api", environment="development", tier="standard")
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["risk_level"] == "low"
    assert plan["policy_decision"]["decision"] == "allow"
    assert plan["status"] == "approved"
    assert plan["approval"] is None
    assert plan["approved_at"] is not None
    assert plan["risk_score"] < 25

    # Nothing runs until execution is requested explicitly.
    assert plan["executions"] == []
    assert plan["actions"][0]["status"] == "proposed"


def test_policy_restricted_resources_block_plan(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="payments-api")
    policy = client.post(
        f"{REM}/policies",
        json={"name": "protect-payments", "restricted_resources": ["payments-*"]},
        headers=auth,
    )
    assert policy.status_code == 201, policy.text
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["status"] == "blocked"
    assert plan["policy_decision"]["decision"] == "deny"
    assert any(r["code"] == "resources.restricted" for r in plan["policy_decision"]["reasons"])


def test_policy_environment_restriction_blocks_plan(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="prod-api", environment="production")
    response = client.post(
        f"{REM}/policies",
        json={"name": "non-prod-only", "allowed_environments": ["development", "staging"]},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["status"] == "blocked"
    assert any(r["code"] == "environment.restricted" for r in plan["policy_decision"]["reasons"])


def test_policy_permitted_actions_and_risk_threshold_block_plan(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="limited-api", environment="production")
    response = client.post(
        f"{REM}/policies",
        json={
            "name": "only-scale-and-low-risk",
            "permitted_actions": ["scale_service"],
            "max_risk_level": "medium",
            "approval_risk_threshold": "low",
            "max_operations_per_incident": 5,
            "max_operations_per_hour": 5,
        },
        headers=auth,
    )
    assert response.status_code == 201, response.text
    plan = _generate(client, auth, incident["id"]).json()
    codes = {r["code"] for r in plan["policy_decision"]["reasons"]}
    assert plan["status"] == "blocked"
    assert {"actions.not_permitted", "risk.exceeds_maximum"} <= codes


def test_policy_approval_threshold_low_requires_approval_for_low_risk(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="dev-threshold-api", environment="development", tier="standard")
    assert _generate(client, auth, incident["id"]).json()["status"] == "approved"

    response = client.post(
        f"{REM}/policies",
        json={"name": "strict-approval", "approval_risk_threshold": "low"},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["risk_level"] == "low"
    assert plan["status"] == "pending_approval"
    assert plan["approval"]["status"] == "pending"


def test_policy_max_operations_per_incident_blocks_second_plan(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ops-limit-api")
    response = client.post(
        f"{REM}/policies",
        json={"name": "single-operation", "max_operations_per_incident": 1},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    first = _generate(client, auth, incident["id"]).json()
    assert first["status"] == "pending_approval"
    # The first plan stays active (pending approval) and consumes the single operation.
    second = _generate(client, auth, incident["id"]).json()
    assert second["status"] == "blocked"
    assert any(r["code"] == "operations.incident_limit" for r in second["policy_decision"]["reasons"])
    # The second plan superseded the first one, so a third attempt is back within the limit.
    third = _generate(client, auth, incident["id"]).json()
    assert third["status"] == "pending_approval"


def test_policy_maintenance_window_blocks_and_allows_rotation(client, auth, monkeypatch, db):
    service, incident = _outage_incident(client, auth, monkeypatch, name="cert-api")
    _add_investigation(db, incident["id"], "certificate_expiry", "TLS certificate expires in 2 hours", 0.9)

    now = datetime.now(UTC)
    closed_day = (now.weekday() + 1) % 7
    payload = {
        "name": "maintenance-window",
        "maintenance_risk_level": "medium",
        "maintenance_windows": [{"days": [closed_day], "start": "03:00", "end": "04:00"}],
    }
    response = client.post(f"{REM}/policies", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    blocked = _generate(client, auth, incident["id"]).json()
    assert blocked["status"] == "blocked"
    assert any(r["code"] == "maintenance_window.closed" for r in blocked["policy_decision"]["reasons"])
    assert blocked["actions"][0]["action_type"] == "rotate_service"
    assert blocked["risk_level"] == "critical"

    policy_id = response.json()["id"]
    update = client.patch(
        f"{REM}/policies/{policy_id}",
        json={"maintenance_windows": [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "00:00"}]},
        headers=auth,
    )
    assert update.status_code == 200, update.text
    allowed = _generate(client, auth, incident["id"]).json()
    assert allowed["status"] == "pending_approval"
    assert allowed["risk_level"] == "critical"


def test_restore_config_uses_registered_known_good_snapshot(client, auth, monkeypatch, db):
    service, incident = _outage_incident(client, auth, monkeypatch, name="config-api")
    _add_investigation(db, incident["id"], "configuration_drift", "Recent deploy changed replica configuration", 0.85)
    snapshot = client.post(
        f"{REM}/services/{service['id']}/config-snapshots",
        json={"version_label": "v1.2.3", "content": {"replicas": 2, "timeout_ms": 800}, "is_known_good": True},
        headers=auth,
    )
    assert snapshot.status_code == 201, snapshot.text
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["actions"][0]["action_type"] == "restore_config"
    assert plan["actions"][0]["parameters"] == {"config_version": "v1.2.3"}
    assert plan["actions"][0]["reversible"] is True

    bad = validate_action(
        db,
        {
            "action_type": "restore_config",
            "target": {"kind": "service", "id": service["id"]},
            "parameters": {"config_version": "v9.9.9"},
        },
    )
    assert bad["valid"] is False
    assert bad["errors"][0]["code"] == "target.config_snapshot_unknown"


# ---- Approvals and authorization --------------------------------------------


def _approve(client, auth, plan_id, **body):
    return client.post(f"{REM}/plans/{plan_id}/approve", json=body, headers=auth)


def test_approval_lifecycle_and_simulated_execution(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="lifecycle-api")
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["status"] == "pending_approval"

    # Execution before approval is rejected.
    early = client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth)
    assert early.status_code == 409

    approved = _approve(client, auth, plan["id"], note="Approved after reviewing evidence")
    assert approved.status_code == 200, approved.text
    approved_plan = approved.json()
    assert approved_plan["status"] == "approved"
    assert approved_plan["approval"]["status"] == "approved"
    assert approved_plan["approval"]["approver_email"] == "admin@sentinel.local"
    assert approved_plan["approval"]["decision_note"] == "Approved after reviewing evidence"
    assert approved_plan["approved_at"] is not None

    executed = client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth)
    assert executed.status_code == 200, executed.text
    done = executed.json()
    assert done["status"] == "executed"
    assert done["executed_at"] is not None
    assert done["actions"][0]["status"] == "executed"
    assert done["actions"][0]["result"]["simulated"] is True
    assert done["executions"][0]["simulated"] is True
    assert done["executions"][0]["status"] == "succeeded"
    assert done["executions"][0]["adapter"] == "simulated"

    audit_actions = [entry["action"] for entry in client.get(f"{REM}/plans/{plan['id']}/audit", headers=auth).json()]
    assert {"plan.created", "approval.approved", "execution.started", "execution.succeeded"} <= set(audit_actions)

    # Already executed plans cannot be executed again with a new request.
    again = client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth)
    assert again.status_code == 409

    incident_detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    event_types = [e["event_type"] for e in incident_detail["events"]]
    assert "remediation_planned" in event_types
    assert "remediation_approved" in event_types
    assert "remediation_executed" in event_types


def test_reject_and_cancel_plan(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="reject-api")
    plan = _generate(client, auth, incident["id"]).json()
    rejected = client.post(f"{REM}/plans/{plan['id']}/reject", json={"note": "Too risky right now"}, headers=auth)
    assert rejected.status_code == 200, rejected.text
    rejected_plan = rejected.json()
    assert rejected_plan["status"] == "rejected"
    assert rejected_plan["approval"]["status"] == "rejected"
    assert rejected_plan["decision_note"] == "Too risky right now"
    assert client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth).status_code == 409

    plan2 = _generate(client, auth, incident["id"]).json()
    cancelled = client.post(f"{REM}/plans/{plan2['id']}/cancel", json={"note": "Superseded manually"}, headers=auth)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["approval"]["status"] == "cancelled"


def test_authorization_roles_and_separation_of_duties(client, auth, monkeypatch, db):
    _create_user(db, "viewer@sentinel.local", "viewer")
    _create_user(db, "operator@sentinel.local", "operator")
    _create_user(db, "admin2@sentinel.local", "admin")
    viewer = _login(client, "viewer@sentinel.local")
    operator = _login(client, "operator@sentinel.local")
    admin2 = _login(client, "admin2@sentinel.local")

    _service, incident = _outage_incident(client, auth, monkeypatch, name="auth-api")

    # Viewers cannot request plans, approve, execute, manage policies or read global audit.
    assert _generate(client, viewer, incident["id"]).status_code == 403
    assert client.post(f"{REM}/policies", json={"name": "viewer-policy"}, headers=viewer).status_code == 403
    assert client.get(f"{REM}/audit", headers=viewer).status_code == 403
    assert client.get(f"{REM}/audit", headers=operator).status_code == 403

    # Operators can request plans but not approve them or change policies.
    plan_response = _generate(client, operator, incident["id"])
    assert plan_response.status_code == 201, plan_response.text
    plan = plan_response.json()
    assert plan["status"] == "pending_approval"
    assert _approve(client, operator, plan["id"]).status_code == 403
    assert client.post(f"{REM}/policies", json={"name": "operator-policy"}, headers=operator).status_code == 403
    assert client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=operator).status_code == 409

    # Separation of duties: when policy forbids self-approval the requester cannot approve their own plan.
    strict = client.post(
        f"{REM}/policies",
        json={"name": "four-eyes", "allow_self_approval": False},
        headers=auth,
    )
    assert strict.status_code == 201, strict.text
    own_plan = _generate(client, auth, incident["id"]).json()
    assert own_plan["policy_decision"]["allow_self_approval"] is False
    self_approval = _approve(client, auth, own_plan["id"])
    assert self_approval.status_code == 403
    other_admin = _approve(client, admin2, own_plan["id"], note="Second admin approval")
    assert other_admin.status_code == 200, other_admin.text
    assert other_admin.json()["status"] == "approved"

    # Viewer cannot execute even an approved plan.
    assert client.post(f"{REM}/plans/{own_plan['id']}/execute", json={}, headers=viewer).status_code == 403


# ---- Staleness, expiry, idempotency -----------------------------------------


def test_stale_plan_is_rejected_after_incident_changes(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="stale-api")
    plan = _generate(client, auth, incident["id"]).json()
    assert plan["status"] == "pending_approval"

    changed = client.patch(
        f"{API}/incidents/{incident['id']}",
        json={"summary": "Updated summary while the plan was pending"},
        headers=auth,
    )
    assert changed.status_code == 200, changed.text

    stale = _approve(client, auth, plan["id"])
    assert stale.status_code == 409
    detail = client.get(f"{REM}/plans/{plan['id']}", headers=auth).json()
    assert detail["status"] == "superseded"
    assert detail["approval"]["status"] == "superseded"
    audit_actions = [entry["action"] for entry in client.get(f"{REM}/plans/{plan['id']}/audit", headers=auth).json()]
    assert "plan.stale_rejected" in audit_actions


def test_stale_plan_is_rejected_at_execution(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="stale-exec-api")
    plan = _generate(client, auth, incident["id"]).json()
    approved = _approve(client, auth, plan["id"])
    assert approved.status_code == 200, approved.text

    changed = client.patch(
        f"{API}/incidents/{incident['id']}",
        json={"summary": "New facts arrived after approval"},
        headers=auth,
    )
    assert changed.status_code == 200, changed.text
    execute = client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth)
    assert execute.status_code == 409
    detail = client.get(f"{REM}/plans/{plan['id']}", headers=auth).json()
    assert detail["status"] == "superseded"
    assert detail["executions"] == []


def test_expired_plan_is_rejected_and_expired_on_approval(client, auth, monkeypatch, db):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="expired-api")
    plan = _generate(client, auth, incident["id"]).json()
    row = db.get(RemediationPlan, uuid.UUID(plan["id"]))
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    response = _approve(client, auth, plan["id"])
    assert response.status_code == 409
    assert "expired" in response.json()["error"]["message"].lower()
    detail = client.get(f"{REM}/plans/{plan['id']}", headers=auth).json()
    assert detail["status"] == "expired"
    assert detail["approval"]["status"] == "expired"


def test_idempotency_for_generation_approval_and_execution(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="idem-api")
    first = _generate(client, auth, incident["id"], idempotency_key="gen-key-1")
    assert first.status_code == 201, first.text
    again = _generate(client, auth, incident["id"], idempotency_key="gen-key-1")
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    assert client.get(f"{REM}/plans", headers=auth).json()["total"] == 1

    plan_id = first.json()["id"]
    approved = _approve(client, auth, plan_id, idempotency_key="decision-key-1")
    assert approved.status_code == 200, approved.text
    approved_again = _approve(client, auth, plan_id, idempotency_key="decision-key-1")
    assert approved_again.status_code == 200
    assert approved_again.json()["status"] == "approved"
    different_key = _approve(client, auth, plan_id, idempotency_key="decision-key-2")
    assert different_key.status_code == 409

    executed = client.post(f"{REM}/plans/{plan_id}/execute", json={"idempotency_key": "exec-key-1"}, headers=auth)
    assert executed.status_code == 200, executed.text
    executed_again = client.post(f"{REM}/plans/{plan_id}/execute", json={"idempotency_key": "exec-key-1"}, headers=auth)
    assert executed_again.status_code == 200
    assert executed_again.json()["status"] == "executed"
    db_exec = db = None  # noqa: F841
    executions = client.get(f"{REM}/plans/{plan_id}", headers=auth).json()["executions"]
    assert len(executions) == len(executed.json()["actions"])
    # A different key cannot re-run an executed plan.
    assert client.post(f"{REM}/plans/{plan_id}/execute", json={"idempotency_key": "exec-key-2"}, headers=auth).status_code == 409

    # A key from another incident cannot be reused for plan generation.
    _service2, incident2 = _outage_incident(client, auth, monkeypatch, name="idem-api-2")
    conflict = _generate(client, auth, incident2["id"], idempotency_key="gen-key-1")
    assert conflict.status_code == 409


def test_idempotency_key_conflict_across_plans_for_execution(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="idem-cross-api")
    plan1 = _generate(client, auth, incident["id"]).json()
    assert _approve(client, auth, plan1["id"]).status_code == 200
    first_exec = client.post(f"{REM}/plans/{plan1['id']}/execute", json={"idempotency_key": "shared-exec-key"}, headers=auth)
    assert first_exec.status_code == 200

    plan2 = _generate(client, auth, incident["id"]).json()
    assert _approve(client, auth, plan2["id"]).status_code == 200
    conflict = client.post(f"{REM}/plans/{plan2['id']}/execute", json={"idempotency_key": "shared-exec-key"}, headers=auth)
    assert conflict.status_code == 409


def test_simulated_adapter_failure_marks_plan_failed_and_skips_remaining(monkeypatch, client, auth):
    service, incident = _outage_incident(client, auth, monkeypatch, name="fail-adapter-api")
    plan = _generate(client, auth, incident["id"]).json()
    assert _approve(client, auth, plan["id"]).status_code == 200

    class FailingAdapter:
        name = "simulated-failing"

        def execute(self, action):
            return {"status": "failed", "error": "Simulated adapter failure", "simulated": True}

    monkeypatch.setitem(adapter_module.ADAPTERS, "restart_service", FailingAdapter())
    result = client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth)
    assert result.status_code == 200, result.text
    failed = result.json()
    assert failed["status"] == "failed"
    assert failed["actions"][0]["status"] == "failed"
    assert failed["executions"][0]["status"] == "failed"
    assert "Simulated adapter failure" in failed["executions"][0]["error_message"]

    monkeypatch.setattr(adapter_module, "ADAPTERS", adapter_module.default_adapters())
    # An approved plan can no longer execute after failure; a fresh plan is required.
    assert client.post(f"{REM}/plans/{plan['id']}/execute", json={}, headers=auth).status_code == 409


# ---- AI proposals -----------------------------------------------------------


def _context_payload(fake: FakeLLM) -> dict:
    return json.loads(fake.calls[-1][1])


def test_invalid_ai_proposal_is_rejected_and_falls_back_to_deterministic(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-invalid-api")
    fake = FakeLLM(
        {
            "title": "AI plan",
            "summary": "Proposes an unsupported command",
            "evidence_ids": [],
            "knowledge_ids": [],
            "actions": [
                {
                    "action_type": "run_shell_command",
                    "target": {"kind": "service", "id": incident["service_id"]},
                    "parameters": {"command": "rm -rf /"},
                    "rationale": "not allowed",
                }
            ],
        }
    )
    plan = remediation_service.generate_plan(
        db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake
    )
    assert plan.source.value == "deterministic"
    assert plan.ai_proposal["status"] == "rejected"
    codes = {e["code"] for e in plan.ai_proposal["errors"]}
    assert "action.unsupported" in codes
    assert all(a.action_type.value != "run_shell_command" for a in plan.actions)
    assert plan.actions and plan.actions[0].action_type.value == "restart_service"


def test_ai_proposal_with_fabricated_evidence_or_unsafe_parameters_is_rejected(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-fabricated-api")

    fake_evidence = FakeLLM(
        {
            "title": "AI plan",
            "summary": "Fabricated evidence",
            "evidence_ids": ["ev-does-not-exist"],
            "knowledge_ids": [],
            "actions": [
                {
                    "action_type": "restart_service",
                    "target": {"kind": "service", "id": incident["service_id"]},
                    "parameters": {"graceful": True, "drain_seconds": 10},
                    "rationale": "Restart",
                    "evidence_ids": ["ev-fake"],
                }
            ],
        }
    )
    plan = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake_evidence)
    assert plan.ai_proposal["status"] == "rejected"
    assert any(e["code"] == "evidence.fabricated" for e in plan.ai_proposal["errors"])
    assert plan.source.value == "deterministic"

    fake_params = FakeLLM(
        {
            "title": "AI plan",
            "summary": "Unsafe params",
            "evidence_ids": [],
            "knowledge_ids": [],
            "actions": [
                {
                    "action_type": "restart_service",
                    "target": {"kind": "service", "id": incident["service_id"]},
                    "parameters": {"script": "systemctl restart"},
                    "rationale": "Restart",
                }
            ],
        }
    )
    plan2 = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake_params)
    assert plan2.ai_proposal["status"] == "rejected"
    assert any(e["code"] == "parameters.unknown" for e in plan2.ai_proposal["errors"])


def test_ai_proposal_out_of_scope_target_is_rejected(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-scope-api")
    other = create_service(client, auth, name="unrelated-api", environment="development", tier="standard")
    fake = FakeLLM(
        {
            "title": "AI plan",
            "summary": "Touches an unrelated service",
            "evidence_ids": [],
            "knowledge_ids": [],
            "actions": [
                {
                    "action_type": "restart_service",
                    "target": {"kind": "service", "id": other["id"]},
                    "parameters": {"graceful": True},
                    "rationale": "Restart unrelated service",
                }
            ],
        }
    )
    plan = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake)
    assert plan.ai_proposal["status"] == "rejected"
    assert any(e["code"] == "target.out_of_scope" for e in plan.ai_proposal["errors"])
    assert all(str(a.target_id) != other["id"] for a in plan.actions)


def test_valid_ai_proposal_is_accepted_and_still_policy_evaluated(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-valid-api")
    fake = FakeLLM({})
    # First pass to learn the incident context (targets and evidence IDs) the planner would send.
    # The empty proposal is rejected by validation and the deterministic plan is used.
    rejected = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake)
    assert rejected.ai_proposal["status"] == "rejected"
    # Now build a valid proposal from the real context payload.
    context = _context_payload(fake)
    target = next(t for t in context["targets"] if t["kind"] == "service")
    evidence_ids = [e["id"] for e in context["evidence"]]
    fake_valid = FakeLLM(
        {
            "title": "AI restart plan",
            "summary": "Restart the unhealthy service based on the availability evidence.",
            "hypotheses_considered": [h["id"] for h in context["hypotheses"]],
            "evidence_ids": evidence_ids[:2],
            "knowledge_ids": [],
            "actions": [
                {
                    "action_type": "restart_service",
                    "target": {"kind": "service", "id": target["id"]},
                    "parameters": {"graceful": True, "drain_seconds": 15},
                    "rationale": "Service is down; a graceful restart is the least invasive action.",
                    "expected_outcome": "Health checks recover.",
                    "evidence_ids": evidence_ids[:2],
                }
            ],
            "preconditions": ["Confirm no deployment is in progress."],
            "rollback_notes": "Restart again or restore the previous known-good configuration.",
            "verification_steps": ["Confirm health checks pass for 5 minutes."],
        }
    )
    plan = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake_valid)
    assert plan.source.value == "ai"
    assert plan.ai_proposal["status"] == "accepted"
    assert plan.actions[0].action_type.value == "restart_service"
    assert plan.actions[0].parameters == {"graceful": True, "drain_seconds": 15}
    assert plan.actions[0].rationale.startswith("Service is down")
    # Policy is still mandatory: a production restart is high risk and awaits human approval.
    assert plan.risk_level.value in ("high", "critical")
    assert plan.status.value == "pending_approval"
    assert plan.policy_decision["decision"] == "require_approval"
    assert any(p["key"].startswith("ai_precondition") for p in plan.preconditions)
    assert any(v["check"].startswith("ai_verification") for v in plan.verification_strategy)


def test_ai_unavailable_falls_back_to_deterministic(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-unavailable-api")
    fake = FakeLLM(error=LLMUnavailable("No AI provider configured"))
    plan = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake)
    assert plan.source.value == "deterministic"
    assert plan.ai_proposal["status"] == "unavailable"
    assert plan.actions and plan.actions[0].action_type.value == "restart_service"


def test_ai_invalid_json_falls_back_to_deterministic(db, client, auth, admin, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="ai-badjson-api")
    fake = FakeLLM(response="this is not json")
    plan = remediation_service.generate_plan(db, uuid.UUID(incident["id"]), admin, source="ai", llm_client=fake)
    assert plan.source.value == "deterministic"
    assert plan.ai_proposal["status"] == "error"


# ---- Finding, caps and audit ------------------------------------------------


def test_plan_listing_filters_and_global_audit(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="list-api")
    plan = _generate(client, auth, incident["id"]).json()
    listed = client.get(f"{REM}/plans", headers=auth).json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == plan["id"]
    by_incident = client.get(f"{REM}/incidents/{incident['id']}/plans", headers=auth).json()
    assert by_incident["total"] == 1
    filtered = client.get(f"{REM}/plans", params={"status": "pending_approval", "risk_level": "high"}, headers=auth).json()
    assert filtered["total"] == 1
    assert client.get(f"{REM}/plans", params={"status": "not-a-status"}, headers=auth).status_code == 400
    assert client.get(f"{REM}/plans/{uuid.uuid4()}", headers=auth).status_code == 404

    audit = client.get(f"{REM}/audit", params={"incident_id": incident["id"]}, headers=auth).json()
    assert audit["total"] >= 2
    assert {"plan.created", "policy.evaluated"} <= {entry["action"] for entry in audit["items"]}


def test_generate_plan_for_resolved_incident_is_rejected(client, auth, monkeypatch):
    _service, incident = _outage_incident(client, auth, monkeypatch, name="resolved-api")
    for target_status in ("investigating", "identified", "monitoring", "resolved"):
        r = client.post(
            f"{API}/incidents/{incident['id']}/status",
            json={"status": target_status, "message": "moving"},
            headers=auth,
        )
        assert r.status_code == 200, r.text
    response = _generate(client, auth, incident["id"])
    assert response.status_code == 400


def test_default_policy_creation_handles_concurrent_requests(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.db.session import SessionLocal
    from app.remediation import policy as policy_module

    barrier = threading.Barrier(2)
    original = policy_module.default_policy_values

    def synchronized_values():
        barrier.wait(timeout=5)
        return original()

    monkeypatch.setattr(policy_module, "default_policy_values", synchronized_values)

    def create():
        session = SessionLocal()
        try:
            created = policy_module.ensure_default_policy(session)
            session.commit()
            return created.name
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create) for _ in range(2)]
        names = [future.result(timeout=10) for future in futures]
    assert names == [policy_module.DEFAULT_POLICY_NAME, policy_module.DEFAULT_POLICY_NAME]
