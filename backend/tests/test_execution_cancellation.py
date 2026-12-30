"""Regression tests for execution lifecycle cancellation, recovery and lease-fencing races."""
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.execution import adapters as execution_adapters
from app.execution import service as execution_service
from app.models.enums import ExecutionRunStatus, ExecutionStepStatus, RollbackStatus
from app.models.execution import ExecutionLog, ExecutionRun, ExecutionStep, ExecutionVerification, InfrastructureBinding
from app.models.user import User
from tests.conftest import API
from tests.test_execution import _approved_plan, _create_binding, _request_run, fake_server  # noqa: F401

EXE = f"{API}/execution"


def _start_run_in_thread(plan_id: str, idempotency_key: str):
    results: dict = {}

    def worker():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as second_client:
            token = second_client.post(
                f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}
            ).json()["access_token"]
            results["response"] = second_client.post(
                f"{EXE}/plans/{plan_id}/runs",
                json={"idempotency_key": idempotency_key},
                headers={"Authorization": f"Bearer {token}"},
            )

    thread = threading.Thread(target=worker)
    thread.start()
    return thread, results


def _cancel_run(run_id, note: str | None = None):
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        actor = session.query(User).filter(User.email == "admin@sentinel.local").one()
        run = execution_service.cancel_execution_run(session, run_id, actor, note=note)
        return run.status, run.error_message
    finally:
        session.close()


def _run_for_plan(db, plan_id: str) -> ExecutionRun:
    db.expire_all()
    return db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan_id)).one()


def _wait_run_for_plan(db, plan_id: str, timeout: float = 10.0) -> ExecutionRun:
    deadline = time.time() + timeout
    while time.time() < deadline:
        db.expire_all()
        run = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan_id)).first()
        if run is not None:
            return run
        time.sleep(0.05)
    raise AssertionError("execution run was not created in time")


def _audit_actions(client, auth, run_id) -> list[str]:
    return [entry["action"] for entry in client.get(f"{EXE}/runs/{run_id}/audit", headers=auth).json()]


def test_cancel_during_authorization_is_not_overwritten(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-authz", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_collect = execution_service.collect_state
    entered = threading.Event()
    release = threading.Event()

    def collect_with_pause(db_session, run, *, phase, since=None):
        if phase == "pre":
            entered.set()
            assert release.wait(15), "authorization collection was never released"
        return real_collect(db_session, run, phase=phase, since=since)

    monkeypatch.setattr(execution_service, "collect_state", collect_with_pause)
    thread, results = _start_run_in_thread(plan["id"], "cancel-authz-1")
    assert entered.wait(15), "run never reached pre-action state collection"
    run = _wait_run_for_plan(db, plan["id"])
    assert run.status == ExecutionRunStatus.authorized

    status, error = _cancel_run(run.id, "maintenance window closed")
    assert status == ExecutionRunStatus.cancelled
    release.set()
    thread.join(20)
    assert not thread.is_alive()

    response = results["response"]
    assert response.status_code == 201, response.text
    final = response.json()
    assert final["status"] == "cancelled"
    assert "maintenance window closed" in (final["error_message"] or "")
    actions = _audit_actions(client, auth, run.id)
    assert "execution.started" not in actions
    assert "execution.step_started" not in actions
    assert "execution.cancelled" in actions
    db.expire_all()
    persisted = db.get(ExecutionRun, run.id)
    assert persisted.status == ExecutionRunStatus.cancelled
    assert "maintenance window closed" in (persisted.error_message or "")
    assert fs.calls == []


def test_cancel_during_verification_is_not_overwritten_by_success(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-verify", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_collect = execution_service.collect_state
    entered = threading.Event()
    release = threading.Event()

    def collect_with_pause(db_session, run, *, phase, since=None):
        if phase == "post":
            entered.set()
            assert release.wait(15), "verification collection was never released"
        return real_collect(db_session, run, phase=phase, since=since)

    monkeypatch.setattr(execution_service, "collect_state", collect_with_pause)
    thread, results = _start_run_in_thread(plan["id"], "cancel-verify-1")
    assert entered.wait(15), "run never reached post-action verification"
    run = _wait_run_for_plan(db, plan["id"])
    assert run.status == ExecutionRunStatus.verifying

    status, error = _cancel_run(run.id, "contained by responder")
    assert status == ExecutionRunStatus.cancelled
    assert "contained by responder" in (error or "")
    release.set()
    thread.join(20)
    assert not thread.is_alive()

    response = results["response"]
    assert response.status_code == 201, response.text
    final = response.json()
    assert final["status"] == "cancelled"
    assert "contained by responder" in (final["error_message"] or "")
    assert final["recovery_verified"] is False
    db.expire_all()
    persisted = db.get(ExecutionRun, run.id)
    assert persisted.status == ExecutionRunStatus.cancelled
    assert persisted.finished_at is not None
    verifications = db.query(ExecutionVerification).filter(ExecutionVerification.run_id == run.id).all()
    assert verifications == []
    actions = _audit_actions(client, auth, run.id)
    assert "execution.succeeded" not in actions
    assert "execution.verification_passed" not in actions
    assert "execution.cancelled" in actions


def test_concurrent_recovery_workers_claim_once(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-recovery-claim", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_execute = execution_adapters.execute

    def crashing_execute(*args, **kwargs):
        raise RuntimeError("worker died mid-adapter-call")

    monkeypatch.setattr(execution_adapters, "execute", crashing_execute)
    with pytest.raises(RuntimeError):
        _request_run(client, auth, plan["id"], idempotency_key="recovery-claim-1")
    monkeypatch.setattr(execution_adapters, "execute", real_execute)

    crashed = _run_for_plan(db, plan["id"])
    assert crashed.status == ExecutionRunStatus.executing
    step = db.query(ExecutionStep).filter(ExecutionStep.run_id == crashed.id).one()
    assert step.status == ExecutionStepStatus.executing
    crashed.lease_expires_at = datetime.now(UTC) - timedelta(seconds=30)
    db.commit()
    expired_at = datetime.now(UTC)

    real_log_event = execution_service.log_event
    first_claim = threading.Event()
    release_first = threading.Event()

    def paused_log_event(db_session, run, level, stage, message, details=None):
        if message.startswith("Recovering execution") and not first_claim.is_set():
            first_claim.set()
            assert release_first.wait(20), "recovery claim was never released"
        return real_log_event(db_session, run, level, stage, message, details)

    monkeypatch.setattr(execution_service, "log_event", paused_log_event)
    outcomes: dict = {}

    def recover(worker_name: str):
        from app.db.session import SessionLocal

        session = SessionLocal()
        try:
            resumed = execution_service.recover_execution_runs(
                session, now=expired_at, run_id=crashed.id, worker=worker_name
            )
            outcomes[worker_name] = [run.id for run in resumed]
        except Exception as exc:  # pragma: no cover - surfaced by the assertions below
            outcomes[worker_name] = exc
        finally:
            session.close()

    first = threading.Thread(target=recover, args=("recovery-A",))
    first.start()
    assert first_claim.wait(20), "first recovery worker never started claiming"
    second = threading.Thread(target=recover, args=("recovery-B",))
    second.start()
    time.sleep(0.5)
    release_first.set()
    first.join(40)
    second.join(40)
    assert not first.is_alive() and not second.is_alive()
    assert not isinstance(outcomes.get("recovery-A"), Exception), outcomes.get("recovery-A")
    assert not isinstance(outcomes.get("recovery-B"), Exception), outcomes.get("recovery-B")

    db.expire_all()
    final = db.get(ExecutionRun, crashed.id)
    assert final.status == ExecutionRunStatus.succeeded
    step = db.query(ExecutionStep).filter(ExecutionStep.run_id == crashed.id).one()
    assert step.status == ExecutionStepStatus.succeeded
    assert step.attempts == 2
    assert len(fs.calls) == 1
    logs = [log for log in db.query(ExecutionLog).filter(ExecutionLog.run_id == crashed.id).all() if "Recovering execution" in log.message]
    assert len(logs) == 1
    actions = _audit_actions(client, auth, crashed.id)
    assert actions.count("execution.recovered") == 1
    worker_results = [outcomes[name] for name in ("recovery-A", "recovery-B") if outcomes.get(name)]
    assert sum(len(items) for items in worker_results) == 1


def test_stale_worker_cannot_commit_after_recovery_takeover(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-stale-worker", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_execute = execution_adapters.execute
    stale_entered = threading.Event()
    release_stale = threading.Event()
    calls = {"count": 0}

    def delaying_execute(binding, action_type, target, parameters, idempotency_key):
        calls["count"] += 1
        if calls["count"] == 1:
            stale_entered.set()
            assert release_stale.wait(25), "stale worker was never released"
            return execution_adapters.AdapterResult(
                ok=True,
                adapter="http_service",
                operation="restart_service",
                message="stale worker result",
                data={},
                status_code=200,
                simulated=False,
            )
        return real_execute(binding, action_type, target, parameters, idempotency_key)

    monkeypatch.setattr(execution_adapters, "execute", delaying_execute)
    thread, results = _start_run_in_thread(plan["id"], "stale-worker-1")
    assert stale_entered.wait(20), "worker never entered the adapter call"
    run = _run_for_plan(db, plan["id"])
    assert run.status == ExecutionRunStatus.executing
    step = db.query(ExecutionStep).filter(ExecutionStep.run_id == run.id).one()
    assert step.status == ExecutionStepStatus.executing
    old_generation = int(run.lease_generation or 0)
    run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db.commit()

    from app.db.session import SessionLocal

    recovery_session = SessionLocal()
    try:
        resumed = execution_service.recover_execution_runs(recovery_session, run_id=run.id, worker="recovery")
        assert len(resumed) == 1
    finally:
        recovery_session.close()

    db.expire_all()
    recovered = db.get(ExecutionRun, run.id)
    assert recovered.status == ExecutionRunStatus.succeeded

    release_stale.set()
    thread.join(25)
    assert not thread.is_alive()
    response = results["response"]
    assert response.status_code == 201, response.text

    db.expire_all()
    final = db.get(ExecutionRun, run.id)
    assert final.status == ExecutionRunStatus.succeeded
    step = db.query(ExecutionStep).filter(ExecutionStep.run_id == run.id).one()
    assert step.status == ExecutionStepStatus.succeeded
    assert step.result.get("message") != "stale worker result"
    actions = _audit_actions(client, auth, run.id)
    assert actions.count("execution.step_succeeded") == 1
    assert db.query(ExecutionVerification).filter(ExecutionVerification.run_id == run.id).count() == 1
    assert final.lease_generation > old_generation


def test_cancel_during_transition_to_verifying_is_not_overwritten(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-tail", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_log_event = execution_service.log_event
    tail_entered = threading.Event()
    release_tail = threading.Event()

    def paused_log_event(db_session, run, level, stage, message, details=None):
        if message.startswith("All steps succeeded"):
            tail_entered.set()
            assert release_tail.wait(20), "verifying transition was never released"
        return real_log_event(db_session, run, level, stage, message, details)

    monkeypatch.setattr(execution_service, "log_event", paused_log_event)
    thread, results = _start_run_in_thread(plan["id"], "cancel-tail-1")
    assert tail_entered.wait(20), "run never reached the transition to verifying"
    run = _wait_run_for_plan(db, plan["id"])

    cancel_outcome: dict = {}

    def cancel_worker():
        try:
            cancel_outcome["result"] = _cancel_run(run.id, "maintenance window closed")
        except Exception as exc:  # pragma: no cover - surfaced by the assertions below
            cancel_outcome["result"] = exc

    cancel_thread = threading.Thread(target=cancel_worker)
    cancel_thread.start()
    time.sleep(0.5)
    release_tail.set()
    cancel_thread.join(20)
    thread.join(20)
    assert not cancel_thread.is_alive() and not thread.is_alive()
    assert not isinstance(cancel_outcome.get("result"), Exception), cancel_outcome.get("result")
    assert cancel_outcome["result"][0] == ExecutionRunStatus.cancelled

    response = results["response"]
    assert response.status_code == 201, response.text
    final = response.json()
    assert final["status"] == "cancelled"
    assert "maintenance window closed" in (final["error_message"] or "")
    db.expire_all()
    persisted = db.get(ExecutionRun, run.id)
    assert persisted.status == ExecutionRunStatus.cancelled
    assert "maintenance window closed" in (persisted.error_message or "")
    assert db.query(ExecutionVerification).filter(ExecutionVerification.run_id == run.id).count() == 0
    actions = _audit_actions(client, auth, run.id)
    assert actions.count("execution.cancelled") == 1
    assert "execution.succeeded" not in actions


def test_cancel_during_executing_step_preserves_original_reason(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(hang_seconds=0.6)
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-reason", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    thread, results = _start_run_in_thread(plan["id"], "cancel-reason-1")

    deadline = time.time() + 15
    run = None
    while time.time() < deadline:
        db.expire_all()
        rows = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan["id"])).all()
        if rows and rows[0].status == ExecutionRunStatus.executing:
            db.expire_all()
            steps = db.query(ExecutionStep).filter(ExecutionStep.run_id == rows[0].id).all()
            if steps and any(step.status == ExecutionStepStatus.executing for step in steps):
                run = rows[0]
                break
        time.sleep(0.05)
    assert run is not None, "run never reached an executing step"

    status, error = _cancel_run(run.id, "rollback window closed")
    assert status == ExecutionRunStatus.executing
    thread.join(25)
    assert not thread.is_alive()

    response = results["response"]
    assert response.status_code == 201, response.text
    final = response.json()
    assert final["status"] == "cancelled"
    assert "rollback window closed" in (final["error_message"] or "")
    db.expire_all()
    persisted = db.get(ExecutionRun, run.id)
    assert persisted.status == ExecutionRunStatus.cancelled
    assert "rollback window closed" in (persisted.error_message or "")
    actions = _audit_actions(client, auth, run.id)
    assert actions.count("execution.cancelled") == 1


def _start_rollback_in_thread(run_id: str, note: str):
    results: dict = {}

    def worker():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as second_client:
            token = second_client.post(
                f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}
            ).json()["access_token"]
            results["response"] = second_client.post(
                f"{EXE}/runs/{run_id}/rollback",
                json={"note": note},
                headers={"Authorization": f"Bearer {token}"},
            )

    thread = threading.Thread(target=worker)
    thread.start()
    return thread, results


def _rollback_ready_run(db, client, auth, monkeypatch, fake_server, name: str, **fake_overrides):
    fs = fake_server(**fake_overrides)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name=name, db=db)
    _create_binding(client, auth, service["id"], fs.url)
    response = _request_run(client, auth, plan["id"], idempotency_key=f"{name}-run")
    assert response.status_code == 201, response.text
    return fs, incident, plan, response.json()


def test_concurrent_rollback_requests_execute_once(db, client, auth, monkeypatch, fake_server):
    fs, _incident, _plan, run = _rollback_ready_run(
        db, client, auth, monkeypatch, fake_server, "rollback-concurrent", ignore_restart_once=True
    )
    assert run["status"] == "failed"
    assert run["rollback_status"] == "available"

    real_execute = execution_adapters.execute
    entered = threading.Event()
    release = threading.Event()
    rollback_calls: list[str] = []

    def paused_execute(binding, action_type, target, parameters, idempotency_key):
        if idempotency_key.startswith("rb:"):
            rollback_calls.append(idempotency_key)
            entered.set()
            assert release.wait(20), "rollback adapter call was never released"
        return real_execute(binding, action_type, target, parameters, idempotency_key)

    monkeypatch.setattr(execution_adapters, "execute", paused_execute)
    thread, results = _start_rollback_in_thread(run["id"], "first rollback")
    try:
        assert entered.wait(20), "rollback never reached the adapter call"
        second = client.post(
            f"{EXE}/runs/{run['id']}/rollback", json={"note": "duplicate rollback"}, headers=auth
        )
        assert second.status_code == 409, second.text
        assert "already in progress" in second.text.lower()
    finally:
        release.set()
    thread.join(25)
    assert not thread.is_alive()

    response = results["response"]
    assert response.status_code == 200, response.text
    final = response.json()
    assert final["status"] == "rolled_back"
    assert final["rollback_status"] == "completed"
    assert final["rollback_result"]["verified"] is True
    assert len(rollback_calls) == 1
    assert len(fs.calls) == 2

    entries = client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()
    actions = [entry["action"] for entry in entries]
    assert actions.count("execution.rollback_started") == 1
    assert actions.count("execution.rollback_step_succeeded") == 1
    assert actions.count("execution.rollback_completed") == 1


def test_stale_rollback_cannot_overwrite_resumed_rollback(db, client, auth, monkeypatch, fake_server):
    fs, _incident, _plan, run = _rollback_ready_run(
        db, client, auth, monkeypatch, fake_server, "rollback-stale", ignore_restart_once=True
    )
    assert run["status"] == "failed"
    assert run["rollback_status"] == "available"

    real_execute = execution_adapters.execute
    entered = threading.Event()
    release = threading.Event()
    state_lock = threading.Lock()
    rollback_attempts: list[str] = []

    def paused_execute(binding, action_type, target, parameters, idempotency_key):
        if idempotency_key.startswith("rb:"):
            with state_lock:
                rollback_attempts.append(idempotency_key)
                attempt = len(rollback_attempts)
            if attempt == 1:
                entered.set()
                assert release.wait(20), "stale rollback was never released"
                raise execution_adapters.AdapterError("stale rollback attempt failed", retryable=False)
        return real_execute(binding, action_type, target, parameters, idempotency_key)

    monkeypatch.setattr(execution_adapters, "execute", paused_execute)
    first_thread, first_results = _start_rollback_in_thread(run["id"], "stale rollback")
    try:
        assert entered.wait(20), "rollback never reached the adapter call"
        from app.db.session import SessionLocal

        session = SessionLocal()
        try:
            stale = session.get(ExecutionRun, uuid.UUID(run["id"]))
            assert stale is not None
            old_generation = int(stale.lease_generation or 0)
            assert stale.rollback_status == RollbackStatus.running
            stale.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
            session.commit()
        finally:
            session.close()

        resume = client.post(
            f"{EXE}/runs/{run['id']}/rollback", json={"note": "resumed rollback"}, headers=auth
        )
        assert resume.status_code == 200, resume.text
        resumed = resume.json()
        assert resumed["status"] == "rolled_back"
        assert resumed["rollback_status"] == "completed"
        assert resumed["rollback_result"]["verified"] is True
        assert resumed["rollback_result"]["note"] == "resumed rollback"
        db.expire_all()
        resumed_row = db.get(ExecutionRun, uuid.UUID(run["id"]))
        assert int(resumed_row.lease_generation or 0) > old_generation
    finally:
        release.set()
    first_thread.join(25)
    assert not first_thread.is_alive()

    stale_response = first_results["response"]
    assert stale_response.status_code == 200, stale_response.text
    stale_final = stale_response.json()
    assert stale_final["status"] == "rolled_back"
    assert stale_final["rollback_status"] == "completed"
    assert stale_final["rollback_result"]["note"] == "resumed rollback"
    assert len(rollback_attempts) == 2
    assert len(fs.calls) == 2

    entries = client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()
    actions = [entry["action"] for entry in entries]
    assert actions.count("execution.rollback_step_failed") == 0
    assert actions.count("execution.rollback_step_succeeded") == 1
    assert actions.count("execution.rollback_completed") == 1


def test_adapter_error_while_cancel_pending_preserves_failure_and_cancel_reason(
    db, client, auth, monkeypatch, fake_server
):
    fs = fake_server(hang_seconds=2.0, fail_ops=["restart"])
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-adapter-error", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    thread, results = _start_run_in_thread(plan["id"], "cancel-adapter-error-1")

    deadline = time.time() + 20
    run = None
    while time.time() < deadline:
        db.expire_all()
        rows = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan["id"])).all()
        if rows and rows[0].status == ExecutionRunStatus.executing:
            db.expire_all()
            steps = db.query(ExecutionStep).filter(ExecutionStep.run_id == rows[0].id).all()
            if steps and any(step.status == ExecutionStepStatus.executing for step in steps):
                run = rows[0]
                break
        time.sleep(0.05)
    assert run is not None, "run never reached an executing step"

    status, _error = _cancel_run(run.id, "maintenance window closed")
    assert status == ExecutionRunStatus.executing

    thread.join(25)
    assert not thread.is_alive()
    response = results["response"]
    assert response.status_code == 201, response.text
    final = response.json()
    assert final["status"] == "failed"
    assert final["cancel_requested"] is True
    assert final["rollback_status"] == "available"
    step = final["steps"][0]
    assert step["status"] == "failed"
    assert "simulated failure of restart" in step["error_message"]
    assert "simulated failure of restart" in final["error_message"]
    assert "cancellation pending" in final["error_message"]
    assert "maintenance window closed" in final["error_message"]

    db.expire_all()
    persisted = db.get(ExecutionRun, run.id)
    assert persisted.status == ExecutionRunStatus.failed
    assert persisted.cancel_requested is True
    assert "maintenance window closed" in (persisted.cancel_reason or "")
    assert "simulated failure of restart" in (persisted.error_message or "")

    entries = client.get(f"{EXE}/runs/{run.id}/audit", headers=auth).json()
    actions = [entry["action"] for entry in entries]
    assert "execution.cancel_requested" in actions
    assert "execution.failed" in actions
    assert "execution.cancelled" not in actions
    failed_entry = next(entry for entry in entries if entry["action"] == "execution.failed")
    assert failed_entry["details"]["cancel_requested"] is True
    assert "maintenance window closed" in failed_entry["details"]["cancel_reason"]
    assert "simulated failure of restart" in failed_entry["details"]["reason"]


def test_rollback_binding_allowlist_failure_is_recorded_not_left_running(
    db, client, auth, monkeypatch, fake_server
):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="rollback-binding-error", db=db)
    binding = _create_binding(client, auth, service["id"], fs.url, allowed_operations=["restart"])
    run = _request_run(client, auth, plan["id"], idempotency_key="rollback-binding-error-run").json()
    assert run["status"] == "succeeded"
    row = db.get(InfrastructureBinding, uuid.UUID(binding["id"]))
    row.allowed_operations = ["rotate"]
    db.commit()

    rolled = client.post(
        f"{EXE}/runs/{run['id']}/rollback", json={"note": "restart no longer allowlisted"}, headers=auth
    )
    assert rolled.status_code == 200, rolled.text
    done = rolled.json()
    assert done["rollback_status"] == "failed"
    assert done["steps"][0]["rollback_status"] == "failed"
    assert done["steps"][0]["rollback_attempts"] == 1
    assert "not allowlisted" in done["steps"][0]["rollback_result"]["error"]
    db.expire_all()
    persisted = db.get(ExecutionRun, uuid.UUID(run["id"]))
    assert persisted.rollback_status == RollbackStatus.failed
    actions = _audit_actions(client, auth, run["id"])
    assert "execution.rollback_step_failed" in actions
    assert "execution.rollback_failed" in actions
