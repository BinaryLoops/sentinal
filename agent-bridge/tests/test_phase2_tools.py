"""Phase 2 agent-communication tests against the scratch PostgreSQL database.

Covers the seven agent tools (api-contract.md 3.4-3.11): claiming, progress,
test results, reviews, blockers, approvals, status; the idempotency rule;
channel isolation including cross-agent denial; and the audit chain.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from agent_bridge.auth.principals import Principal
from agent_bridge.auth.provisioning import add_bearer_credential, add_principal, ensure_agents
from agent_bridge.db.models import (
    Agent,
    AuditLog,
    Blocker,
    Principal as PrincipalRow,
    Review,
    Task,
    TaskEvent,
)
from agent_bridge.services import tasks as task_service
from agent_bridge.services.handlers import call_tool
from agent_bridge.tools.registry import TOOLS_BY_NAME

_TABLES = (
    "audit_log",
    "idempotency_records",
    "approvals",
    "blockers",
    "reviews",
    "test_results",
    "progress_reports",
    "task_events",
    "tasks",
    "credentials",
    "principals",
    "agents",
    "channels",
)

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db(settings):
    engine = create_engine(settings.database_url.get_secret_value())
    with engine.begin() as conn:
        for table in _TABLES:
            conn.exec_driver_sql(f"TRUNCATE {table} CASCADE")
    yield engine
    engine.dispose()


@pytest.fixture()
def session(db):
    with Session(db) as session:
        yield session


@pytest.fixture()
def seeded(session):
    """m16/m17 channels, agents, one bearer principal per agent and a coordinator."""
    ensure_agents(session)
    principals = {}
    tokens = {}
    for key in ("m16", "m17"):
        principal = add_principal(session, f"p_{key}", f"{key}_agent", f"Agent {key.upper()}")
        _, token = add_bearer_credential(session, principal, "t" * 40)
        principals[key] = principal
        tokens[key] = token
    principals["coordinator"] = add_principal(session, "p_coord", "coordinator", "Coordinator")
    session.commit()
    return principals


def make_principal(session: Session, role: str, channel: str | None, principal_key: str | None = None) -> Principal:
    if principal_key is None:
        principal_key = {"m16_agent": "p_m16", "m17_agent": "p_m17", "coordinator": "p_coord"}.get(role, "p_test")
    row = session.execute(select(PrincipalRow).where(PrincipalRow.principal_key == principal_key)).scalar_one()
    return Principal(
        id=row.id,
        principal_key=row.principal_key,
        role=role,
        display_name=row.display_name,
        channel=channel,
        credential_id=uuid.uuid4(),
        credential_type="bearer",
        auth_method="bearer",
    )


def add_task(
    session: Session,
    *,
    channel: str = "m16",
    agent: str = "m16",
    status: str = "assigned",
    priority: int = 50,
    title: str = "Fix the flaky test",
    created_at: datetime | None = None,
) -> Task:
    created_by = session.execute(select(PrincipalRow.id).order_by(PrincipalRow.principal_key).limit(1)).scalar_one()
    task = Task(
        channel_key=channel,
        assigned_agent_key=agent,
        title=title,
        description="desc",
        acceptance_criteria="criteria",
        priority=priority,
        status=status,
        created_by_principal_id=created_by,
        created_at=created_at or NOW,
        updated_at=NOW,
    )
    session.add(task)
    session.flush()
    return task


def invoke(session, settings, principal, tool: str, arguments: dict):
    return call_tool(session, settings, principal=principal, spec=TOOLS_BY_NAME[tool], arguments=arguments, request_id="req-test0123456789abcd")


def progress_args(task, key="k-test-0001", **overrides):
    args = {"task_id": str(task.id), "summary": "made progress", "idempotency_key": key}
    args.update(overrides)
    return args


# ---------------------------------------------------------------------------
# 3.5 get_next_task: claiming


def test_claim_returns_assigned_task(session, settings, seeded):
    task = add_task(session)
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-0001"})
    assert body["claimed"] is True
    assert body["agent_state"] == "working"
    assert body["task"]["id"] == str(task.id)
    assert body["task"]["status"] == "in_progress"
    assert session.get(Task, task.id).started_at is not None
    event = session.execute(select(TaskEvent).where(TaskEvent.task_id == task.id, TaskEvent.event_type == "task_claimed")).scalar_one()
    assert event.task_id == task.id


def test_claim_priority_then_oldest(session, settings, seeded):
    low = add_task(session, priority=10, title="low")
    old_high = add_task(session, priority=90, title="old high", created_at=NOW - timedelta(hours=2))
    new_high = add_task(session, priority=90, title="new high", created_at=NOW - timedelta(hours=1))
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-order-0001"})
    assert body["task"]["id"] == str(old_high.id)
    for task in (low, new_high):
        assert session.get(Task, task.id).status == "assigned"


def test_claim_returns_work_in_progress(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-wip-01"})
    assert body["claimed"] is False
    assert body["agent_state"] == "working"
    assert body["task"]["id"] == str(task.id)


def test_claim_blocked_when_open_blocker(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.add(Blocker(task_id=task.id, agent_key="m16", severity="high", needs="access", summary="no creds"))
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-blocked-1"})
    assert body["agent_state"] == "blocked"
    assert body["task"]["blocked"] is True


def test_claim_waiting_review(session, settings, seeded):
    task = add_task(session, status="review")
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-review-1"})
    assert body["agent"] == "m16"
    assert body["claimed"] is False
    assert body["agent_state"] == "waiting_review"
    assert body["task"] is None


def test_claim_idle(session, settings, seeded):
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-idle-01"})
    assert body["agent"] == "m16"
    assert body["claimed"] is False
    assert body["agent_state"] == "idle"
    assert body["task"] is None


def test_claim_does_not_touch_other_channel(session, settings, seeded):
    m17_task = add_task(session, channel="m17", agent="m17")
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_next_task", {"idempotency_key": "claim-scope-1"})
    assert body["claimed"] is False
    assert session.get(Task, m17_task.id).status == "assigned"


# ---------------------------------------------------------------------------
# Idempotency


def test_mutating_replay_returns_stored_body(session, settings, seeded):
    task = add_task(session)
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")
    args = {"idempotency_key": "idem-progress-01"}
    first = invoke(session, settings, principal, "get_next_task", args)
    session.commit()
    second = invoke(session, settings, principal, "get_next_task", args)
    session.commit()
    assert first == second
    # No replay without matching key: idle on the second call
    third = invoke(session, settings, principal, "get_next_task", {"idempotency_key": "idem-progress-02"})
    assert third["claimed"] is False and third["agent_state"] == "working"


def test_idempotency_conflict_on_different_arguments(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")
    invoke(session, settings, principal, "submit_progress", progress_args(task, key="idem-conf-01", summary="first"))
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(session, settings, principal, "submit_progress", progress_args(task, key="idem-conf-01", summary="second"))
    assert excinfo.value.code == "idempotency_conflict"


def test_idempotency_scoped_per_principal(session, settings, seeded):
    m16_task = add_task(session, channel="m16", agent="m16", status="in_progress")
    m17_task = add_task(session, channel="m17", agent="m17", status="in_progress")
    session.commit()
    first = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "submit_progress", progress_args(m16_task, key="shared-key-01", summary="m16 work"))
    second = invoke(session, settings, make_principal(session, "m17_agent", "m17"), "submit_progress", progress_args(m17_task, key="shared-key-01", summary="m17 work"))
    assert first["progress"]["task_id"] == str(m16_task.id)
    assert second["progress"]["task_id"] == str(m17_task.id)


# ---------------------------------------------------------------------------
# 3.6 submit_progress


def test_progress_sequences_and_event(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")
    first = invoke(session, settings, principal, "submit_progress", progress_args(task, key="seq-0001", percent=40))
    second = invoke(session, settings, principal, "submit_progress", progress_args(task, key="seq-0002", percent=80))
    session.commit()
    assert first["progress"]["sequence"] == 1
    assert second["progress"]["sequence"] == 2
    events = session.execute(select(TaskEvent).where(TaskEvent.task_id == task.id, TaskEvent.event_type == "progress_submitted")).scalars().all()
    assert len(events) == 2


def test_progress_rejected_on_assigned_task(session, settings, seeded):
    task = add_task(session, status="assigned")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(session, settings, make_principal(session, "m16_agent", "m16"), "submit_progress", progress_args(task))
    assert excinfo.value.code == "invalid_transition"


def test_progress_cross_agent_denied(session, settings, seeded):
    m17_task = add_task(session, channel="m17", agent="m17", status="in_progress")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(session, settings, make_principal(session, "m16_agent", "m16"), "submit_progress", progress_args(m17_task))
    assert excinfo.value.code == "task_not_found"
    attempt = session.execute(select(AuditLog).where(AuditLog.action == "security.cross_channel_attempt")).scalar_one()
    assert attempt.outcome == "denied"


# ---------------------------------------------------------------------------
# 3.7 submit_test_results


def test_results_passed_ok(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "submit_test_results",
        {
            "task_id": str(task.id), "command": "pytest -q", "result": "passed", "exit_code": 0,
            "counts": {"total": 5, "passed": 5, "failed": 0, "skipped": 0, "errors": 0},
            "idempotency_key": "tests-pass-0001",
        },
    )
    assert body["test_result"]["result"] == "passed"


def test_results_total_mismatch(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(
            session, settings, make_principal(session, "m16_agent", "m16"),
            "submit_test_results",
            {
                "task_id": str(task.id), "command": "pytest -q", "result": "passed",
                "counts": {"total": 6, "passed": 5, "failed": 0, "skipped": 0, "errors": 0},
                "idempotency_key": "tests-bad-0001",
            },
        )
    assert excinfo.value.code == "invalid_input"


@pytest.mark.parametrize(
    ("result", "counts", "exit_code"),
    [
        ("passed", {"total": 5, "passed": 4, "failed": 1, "skipped": 0, "errors": 0}, None),
        ("failed", {"total": 5, "passed": 5, "failed": 0, "skipped": 0, "errors": 0}, 3),
        ("error", {"total": 5, "passed": 5, "failed": 0, "skipped": 0, "errors": 0}, None),
        ("failed", {"total": 5, "passed": 4, "failed": 1, "skipped": 0, "errors": 0}, 0),
    ],
)
def test_results_guard_rules(session, settings, seeded, result, counts, exit_code):
    task = add_task(session, status="in_progress")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(
            session, settings, make_principal(session, "m16_agent", "m16"),
            "submit_test_results",
            {
                "task_id": str(task.id), "command": "pytest -q", "result": result, "exit_code": exit_code,
                "counts": counts, "idempotency_key": "tests-guard-1",
            },
        )
    assert excinfo.value.code == "invalid_input"


def test_results_accepted_on_review(session, settings, seeded):
    task = add_task(session, status="review")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "submit_test_results",
        {
            "task_id": str(task.id), "command": "pytest -q", "result": "failed", "exit_code": 1,
            "counts": {"total": 5, "passed": 4, "failed": 1, "skipped": 0, "errors": 0},
            "idempotency_key": "tests-review-1",
        },
    )
    assert body["test_result"]["result"] == "failed"


# ---------------------------------------------------------------------------
# 3.8 request_code_review


def test_review_requires_tests_for_commit(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(
            session, settings, make_principal(session, "m16_agent", "m16"),
            "request_code_review",
            {"task_id": str(task.id), "summary": "done", "repository": "BinaryLoops/sentinal", "commit_sha": "a" * 40, "idempotency_key": "review-0001"},
        )
    assert excinfo.value.details["reason"] == "tests_not_recorded_for_commit"


def test_review_success(session, settings, seeded):
    task = add_task(session, status="in_progress")
    sha = "b" * 40
    invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "submit_test_results",
        {"task_id": str(task.id), "command": "pytest -q", "result": "passed", "exit_code": 0, "commit_sha": sha,
         "counts": {"total": 5, "passed": 5, "failed": 0, "skipped": 0, "errors": 0}, "idempotency_key": "review-prep-1"},
    )
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "request_code_review",
        {"task_id": str(task.id), "summary": "done", "repository": "BinaryLoops/sentinal", "commit_sha": sha, "idempotency_key": "review-0002"},
    )
    session.commit()
    assert body["review"]["status"] == "requested"
    assert session.get(Task, task.id).status == "review"


# ---------------------------------------------------------------------------
# 3.9 report_blocker


def test_blocker_success(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "report_blocker",
        {"task_id": str(task.id), "severity": "high", "needs": "access", "summary": "need db creds", "idempotency_key": "blocker-001"},
    )
    assert body["blocker"]["status"] == "open"
    assert session.get(Task, task.id).status == "in_progress"


# ---------------------------------------------------------------------------
# 3.10 request_approval


def test_approval_git_commit_success(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "request_approval",
        {"task_id": str(task.id), "action_type": "git_commit", "repository": "BinaryLoops/sentinal", "branch": "feature/x",
         "justification": "ship fix", "plan_summary": "one commit", "idempotency_key": "appr-0001"},
    )
    assert body["approval"]["status"] == "pending"
    assert len(body["approval"]["target_fingerprint"]) == 64


def test_approval_merge_requires_approved_review(session, settings, seeded):
    task = add_task(session, status="completed")
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(
            session, settings, make_principal(session, "m16_agent", "m16"),
            "request_approval",
            {"task_id": str(task.id), "action_type": "git_merge", "repository": "BinaryLoops/sentinal", "branch": "feature/x",
             "target_branch": "main", "commit_sha": "c" * 40, "justification": "merge", "plan_summary": "merge", "idempotency_key": "appr-0002"},
        )
    assert excinfo.value.code == "review_required"


def test_approval_pending_duplicate_conflict(session, settings, seeded):
    task = add_task(session, status="in_progress")
    args = {"task_id": str(task.id), "action_type": "git_commit", "repository": "BinaryLoops/sentinal", "branch": "feature/x",
            "justification": "ship fix", "plan_summary": "one commit"}
    invoke(session, settings, make_principal(session, "m16_agent", "m16"), "request_approval", {**args, "idempotency_key": "appr-dup-0001"})
    session.commit()
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(session, settings, make_principal(session, "m16_agent", "m16"), "request_approval", {**args, "idempotency_key": "appr-dup-0002"})
    assert excinfo.value.details["reason"] == "approval_already_open"


# ---------------------------------------------------------------------------
# 3.4 get_agent_status


def test_status_agent_own_view(session, settings, seeded):
    add_task(session, status="in_progress")
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_agent_status", {})
    assert len(body["agents"]) == 1
    entry = body["agents"][0]
    assert entry["agent"] == "m16" and entry["state"] == "working"


def test_status_cross_agent_denied(session, settings, seeded):
    from agent_bridge.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_agent_status", {"agent": "m17"})
    assert excinfo.value.code == "agent_scope_denied"


def test_status_coordinator_both_and_filtered(session, settings, seeded):
    body = invoke(session, settings, make_principal(session, "coordinator", None, "p_coord"), "get_agent_status", {})
    assert [entry["agent"] for entry in body["agents"]] == ["m16", "m17"]
    filtered = invoke(session, settings, make_principal(session, "coordinator", None, "p_coord"), "get_agent_status", {"agent": "m17"})
    assert [entry["agent"] for entry in filtered["agents"]] == ["m17"]


def test_status_offline_state(session, settings, seeded):
    session.get(Agent, "m16").last_seen_at = NOW - timedelta(hours=2)
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "get_agent_status", {})
    assert body["agents"][0]["state"] == "offline"


# ---------------------------------------------------------------------------
# Audit chain


def test_audit_chain_verifies_and_detects_tamper(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")
    invoke(session, settings, principal, "get_next_task", {"idempotency_key": "audit-0001"})
    invoke(session, settings, principal, "submit_progress", progress_args(task, key="audit-0002"))
    session.commit()
    from agent_bridge.audit.chain import verify_audit_chain

    rows = session.execute(select(AuditLog).order_by(AuditLog.id)).scalars().all()
    assert verify_audit_chain(rows, settings.audit_keys()) is None
    rows[-1].entry_hash = "f" * 64
    assert verify_audit_chain(rows, settings.audit_keys()) == rows[-1].id


def test_role_matrix_for_agent_tools(session, settings, seeded):
    assert TOOLS_BY_NAME["get_agent_status"].read_only is True
    for name in ("get_next_task", "submit_progress", "submit_test_results", "request_code_review", "report_blocker", "request_approval"):
        spec = TOOLS_BY_NAME[name]
        assert spec.read_only is False
        assert "m16_agent" in spec.roles and "m17_agent" in spec.roles


# ---------------------------------------------------------------------------
# Regression: D2 — created-row ids must be UUID strings, never "None"
# (api-contract.md 3.5-3.11: every mutating tool returns the created record's
# UUID; the envelope fragments are built after flush).


def _assert_uuid(value):
    parsed = uuid.UUID(value)
    assert str(parsed) == value


def test_progress_returns_real_id(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(session, settings, make_principal(session, "m16_agent", "m16"), "submit_progress", progress_args(task, key="d2-prog-0001"))
    _assert_uuid(body["progress"]["id"])
    assert body["progress"]["task_id"] == str(task.id)
    assert body["progress"]["recorded_at"] is not None


def test_test_results_returns_real_id(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "submit_test_results",
        {"task_id": str(task.id), "command": "pytest -q", "result": "passed", "exit_code": 0, "commit_sha": "d" * 40,
         "counts": {"total": 3, "passed": 3, "failed": 0, "skipped": 0, "errors": 0}, "idempotency_key": "d2-tests-0001"},
    )
    _assert_uuid(body["test_result"]["id"])
    assert body["test_result"]["task_id"] == str(task.id)


def test_review_returns_real_id(session, settings, seeded):
    task = add_task(session, status="in_progress")
    sha = "e" * 40
    invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "submit_test_results",
        {"task_id": str(task.id), "command": "pytest -q", "result": "passed", "exit_code": 0, "commit_sha": sha,
         "counts": {"total": 2, "passed": 2, "failed": 0, "skipped": 0, "errors": 0}, "idempotency_key": "d2-review-prep"},
    )
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "request_code_review",
        {"task_id": str(task.id), "summary": "done", "repository": "BinaryLoops/sentinal", "commit_sha": sha, "idempotency_key": "d2-review-0001"},
    )
    _assert_uuid(body["review"]["id"])
    assert body["review"]["task_id"] == str(task.id)


def test_blocker_returns_real_id(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "report_blocker",
        {"task_id": str(task.id), "severity": "high", "needs": "access", "summary": "need creds", "idempotency_key": "d2-blocker-01"},
    )
    _assert_uuid(body["blocker"]["id"])
    assert body["blocker"]["task_id"] == str(task.id)


def test_approval_returns_real_id(session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    body = invoke(
        session, settings, make_principal(session, "m16_agent", "m16"),
        "request_approval",
        {"task_id": str(task.id), "action_type": "git_commit", "repository": "BinaryLoops/sentinal", "branch": "feature/x",
         "justification": "ship fix", "plan_summary": "one commit", "idempotency_key": "d2-appr-00001"},
    )
    _assert_uuid(body["approval"]["id"])
    assert body["approval"]["task_id"] == str(task.id)


# ---------------------------------------------------------------------------
# Regression: D1 — denial-path audit survives the dispatcher's transaction
# rollback. The dispatcher's audit row was previously appended inside the
# same transaction the rollback discards, losing the cross-channel denial
# record (security-model.md, api-contract.md:270). Now the denial event is
# committed on an independent connection before the ApiError propagates.


def test_cross_channel_denial_audit_survives_rollback(db, session, settings, seeded):
    """Drive the denial through a session_factory.begin() transaction boundary,
    roll it back the way the HTTP dispatcher does, and verify the audit event
    was persisted anyway on an independent connection."""
    task = add_task(session, channel="m16", agent="m16", status="in_progress")
    session.commit()

    engine = db
    denial_api_error = None
    try:
        with engine.begin() as outer:
            outer_session = Session(bind=outer)
            try:
                invoke(outer_session, settings, make_principal(session, "m17_agent", "m17"), "submit_progress", progress_args(task, key="d1-deny-0001"))
            except Exception as exc:
                denial_api_error = exc
            raise SystemError("simulated dispatcher rollback of the outer transaction")
    except SystemError:
        pass

    from agent_bridge.errors import ApiError

    assert isinstance(denial_api_error, ApiError)
    assert denial_api_error.code == "task_not_found"

    # The business change attempted by the denied call must be gone...
    from agent_bridge.db.models import ProgressReport

    assert session.execute(select(ProgressReport)).scalars().all() == []
    # ...but the denial audit event must have survived the rollback.
    events = session.execute(
        select(AuditLog).where(AuditLog.action == "security.cross_channel_attempt", AuditLog.outcome == "denied")
    ).scalars().all()
    assert len(events) == 1
    event = events[0]
    assert event.channel_key == "m17"
    assert str(event.task_id) == str(task.id)
    assert event.details["requested_channel"] == "m17"
    assert event.details["task_channel"] == "m16"
    assert event.principal_role == "m17_agent"
    from agent_bridge.audit.chain import verify_audit_chain

    assert verify_audit_chain(
        session.execute(select(AuditLog).order_by(AuditLog.id)).scalars().all(), settings.audit_keys()
    ) is None


def test_cross_channel_denial_audit_persists_when_rolled_back_explicitly(db, session, settings, seeded):
    """Same denial, but with an explicit session.rollback() on the caller's
    transaction — the exact dispatcher rollback shape (mcp_server.py)."""
    task = add_task(session, channel="m16", agent="m16", status="in_progress")
    session.commit()

    engine = db
    denied = False
    with engine.begin() as outer:
        outer_session = Session(bind=outer)
        try:
            invoke(outer_session, settings, make_principal(session, "m17_agent", "m17"), "submit_progress", progress_args(task, key="d1-deny-0002"))
        except Exception:
            denied = True
            outer_session.rollback()
    assert denied

    events = session.execute(
        select(AuditLog).where(AuditLog.action == "security.cross_channel_attempt", AuditLog.outcome == "denied")
    ).scalars().all()
    assert len(events) == 1


def test_own_channel_call_writes_no_denial_audit(session, settings, seeded):
    task = add_task(session, channel="m16", agent="m16", status="in_progress")
    session.commit()
    invoke(session, settings, make_principal(session, "m16_agent", "m16"), "submit_progress", progress_args(task, key="d1-own-00001"))
    session.commit()
    denials = session.execute(
        select(AuditLog).where(AuditLog.action == "security.cross_channel_attempt")
    ).scalars().all()
    assert denials == []


# ---------------------------------------------------------------------------
# Exit gate: full agent-visible task lifecycle (roadmap Phase 4). The admin
# control-plane decisions (Phase 5) are simulated at the data layer, which is
# exactly what those endpoints will do through the same services.


def test_full_task_lifecycle_from_claim_to_merge_approval(db, session, settings, seeded):
    task = add_task(session, status="assigned")
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")

    claimed = invoke(session, settings, principal, "get_next_task", {"idempotency_key": "lc-claim-0001"})
    assert claimed["claimed"] is True
    assert claimed["task"]["id"] == str(task.id)
    assert claimed["task"]["status"] == "in_progress"

    progress = invoke(
        session, settings, principal, "submit_progress", progress_args(task, key="lc-prog-0001", percent=50)
    )
    _assert_uuid(progress["progress"]["id"])

    test_results = invoke(
        session,
        settings,
        principal,
        "submit_test_results",
        {
            "task_id": str(task.id),
            "idempotency_key": "lc-tests-0001",
            "command": "pytest -q",
            "result": "passed",
            "counts": {"total": 45, "passed": 45, "failed": 0, "skipped": 0, "errors": 0},
            "duration_seconds": 10.2,
            "commit_sha": "abc1234",
        },
    )
    _assert_uuid(test_results["test_result"]["id"])

    review = invoke(
        session,
        settings,
        principal,
        "request_code_review",
        {
            "task_id": str(task.id),
            "idempotency_key": "lc-rev-0001",
            "summary": "ready for review",
            "repository": "BinaryLoops/sentinal",
            "commit_sha": "abc1234",
            "branch": "feature/agent-bridge",
            "files": ["src/x.py"],
        },
    )
    _assert_uuid(review["review"]["id"])
    assert review["task"]["status"] == "review"
    session.commit()

    # Admin decision (Phase 5 surface): approve the review and complete the task.
    review_row = session.execute(select(Review).where(Review.task_id == task.id)).scalar_one()
    review_row.status = "approved"
    task.status = "completed"
    task.completed_at = NOW
    session.commit()

    merge = invoke(
        session,
        settings,
        principal,
        "request_approval",
        {
            "task_id": str(task.id),
            "idempotency_key": "lc-merge-0001",
            "action_type": "git_merge",
            "repository": "BinaryLoops/sentinal",
            "branch": "feature/agent-bridge",
            "target_branch": "main",
            "commit_sha": "abc1234",
            "justification": "ship it",
            "plan_summary": "the plan",
        },
    )
    _assert_uuid(merge["approval"]["id"])
    assert merge["approval"]["status"] == "pending"

    events = session.execute(
        select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.id)
    ).scalars().all()
    assert [event.event_type for event in events] == [
        "task_claimed",
        "progress_submitted",
        "test_results_submitted",
        "review_requested",
        "approval_requested",
    ]


def test_blocked_task_reclaim_reports_blocked_state(db, session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()
    principal = make_principal(session, "m16_agent", "m16")

    blocker = invoke(
        session,
        settings,
        principal,
        "report_blocker",
        {
            "task_id": str(task.id),
            "idempotency_key": "blk-lc-0001",
            "severity": "high",
            "needs": "clarification",
            "summary": "cannot continue",
        },
    )
    _assert_uuid(blocker["blocker"]["id"])

    reclaim = invoke(session, settings, principal, "get_next_task", {"idempotency_key": "blk-lc-0002"})
    assert reclaim["claimed"] is False
    assert reclaim["agent_state"] == "blocked"
    assert reclaim["task"]["id"] == str(task.id)
    assert reclaim["task"]["blocked"] is True


# ---------------------------------------------------------------------------
# Exit gate: concurrent access (roadmap Phase 4) — one database, two sessions.
# `call_tool` commits nothing itself, so each thread drives its own
# engine.begin() transaction the way the HTTP dispatcher does.


def _thread_engine(settings):
    return create_engine(settings.database_url.get_secret_value())


def test_concurrent_claims_assign_task_once(db, session, settings, seeded):
    add_task(session, status="assigned")
    session.commit()

    barrier = threading.Barrier(2)
    outcomes = {}

    def claim(tag):
        engine = _thread_engine(settings)
        try:
            with engine.begin() as conn:
                inner = Session(bind=conn)
                try:
                    barrier.wait()
                    body = invoke(
                        inner, settings, make_principal(session, "m16_agent", "m16"),
                        "get_next_task", {"idempotency_key": f"race-claim-{tag}"},
                    )
                    outcomes[tag] = body
                finally:
                    inner.close()
        finally:
            engine.dispose()

    threads = [threading.Thread(target=claim, args=(tag,)) for tag in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert all(isinstance(outcome, dict) for outcome in outcomes.values()), outcomes

    claimed = [body for body in outcomes.values() if body["claimed"]]
    not_claimed = [body for body in outcomes.values() if not body["claimed"]]
    assert len(claimed) == 1
    assert len(not_claimed) == 1
    assert not_claimed[0]["task"] is None
    assert not_claimed[0]["agent_state"] == "idle"

    rows = session.execute(select(Task)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "in_progress"


def test_concurrent_same_idempotency_key_commits_exactly_once(db, session, settings, seeded):
    task = add_task(session, status="in_progress")
    session.commit()

    barrier = threading.Barrier(2)
    outcomes = {}

    def submit(tag):
        engine = _thread_engine(settings)
        try:
            with engine.begin() as conn:
                inner = Session(bind=conn)
                try:
                    barrier.wait()
                    try:
                        body = invoke(
                            inner, settings, make_principal(session, "m16_agent", "m16"),
                            "submit_progress", progress_args(task, key="race-key-0001", percent=10 + tag),
                        )
                        outcomes[tag] = body
                    except Exception as exc:  # noqa: BLE001 - the loser's outcome is asserted below
                        outcomes[tag] = exc
                finally:
                    inner.close()
        finally:
            engine.dispose()

    threads = [threading.Thread(target=submit, args=(tag,)) for tag in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    # Exactly one winner; the loser must fail without committing a second row
    # (it hits either the idempotency-record primary key or the per-task
    # progress-sequence unique constraint, depending on interleaving). The
    # exit-gate invariant is the exactly-once business effect.
    winners = [value for value in outcomes.values() if isinstance(value, dict)]
    losers = [value for value in outcomes.values() if isinstance(value, Exception)]
    assert len(winners) == 1 and len(losers) == 1

    from agent_bridge.db.models import IdempotencyRecord, ProgressReport

    assert len(session.execute(select(ProgressReport)).scalars().all()) == 1
    assert len(session.execute(select(IdempotencyRecord)).scalars().all()) == 1
