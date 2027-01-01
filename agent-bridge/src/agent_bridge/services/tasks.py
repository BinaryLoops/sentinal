"""Task lifecycle services (Phase 2).

Implements api-contract.md sections 3.4-3.11 on top of the Phase 1 schema:
status, claiming, progress, test results, reviews, blockers and approvals.
Every public function runs inside the caller's transaction and raises `ApiError`
from the error catalogue; services/handlers.py turns those into MCP tool errors.
The schema guarantees at most one active task per agent (partial unique index on
tasks(assigned_agent_key) WHERE status IN ('in_progress', 'review')).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Connection, select, text
from sqlalchemy.orm import Session, sessionmaker

from ..audit.chain import append_audit_event, append_denial_audit_event
from ..config import Settings
from ..db.models import (
    CHANNELS,
    TASK_STATUSES,
    Agent,
    Approval,
    Blocker,
    ProgressReport,
    Review,
    Task,
    TaskEvent,
    TestResult,
)
from ..errors import ApiError

_LIST_CAP = 20
_EXCERPT_MAX_CHARS = 4000
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# api-contract.md 3.7: log excerpts are redacted (bearer tokens, sbr_ tokens,
# JWTs, secret=/token= patterns) before storage. sbr_ and key=value patterns
# reuse the logging redaction shapes; JWTs are handled here.
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_SBR_PATTERN = re.compile(r"sbr_[a-z0-9]{12}_[A-Za-z0-9_-]{43}")
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b")
_KEY_VALUE_PATTERN = re.compile(
    r"(?i)\b([a-z0-9_]*(?:token|secret|password|pepper|api_key)[a-z0-9_]*)(\s*[=:]\s*)([^\s,;}]+)"
)


def _redact_excerpt(text: str | None) -> str | None:
    if text is None:
        return None
    redacted = _JWT_PATTERN.sub("[REDACTED]", text)
    redacted = _BEARER_PATTERN.sub(lambda m: f"{m.group(1)} [REDACTED]", redacted)
    redacted = _SBR_PATTERN.sub("[REDACTED]", redacted)
    redacted = _KEY_VALUE_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", redacted)
    return redacted[:_EXCERPT_MAX_CHARS]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime(_TIME_FORMAT)


def _touch_agent(session: Session, agent_key: str | None) -> None:
    if agent_key is None:
        return
    agent = session.get(Agent, agent_key)
    if agent is not None:
        agent.last_seen_at = _now()


def _audit_tool_call(
    session: Session,
    settings: Settings,
    *,
    action: str,
    principal_id: uuid.UUID | None,
    role: str | None,
    channel_key: str | None,
    request_id: str | None,
    task_id: uuid.UUID | None = None,
    resource_type: str = "tool_call",
    resource_id: str | None = None,
    outcome: str = "success",
    details: dict[str, Any] | None = None,
) -> None:
    append_audit_event(
        session,
        keys=settings.audit_keys(),
        key_version=settings.audit_hmac_key_version,
        action=action,
        outcome=outcome,
        surface="mcp",
        request_id=request_id,
        principal_id=principal_id,
        principal_role=role,
        channel_key=channel_key,
        task_id=task_id,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    )


def _denial_session_factory(session: Session) -> sessionmaker[Session]:
    """A session factory on the caller's engine, for the denial-audit transaction.

    The dispatcher binds sessions to the engine; `get_bind()` therefore returns
    that engine and the denial session runs on its own connection, independent
    of the caller's (about to roll back) transaction.
    """
    bind = session.get_bind()
    engine = bind.engine if isinstance(bind, Connection) else bind
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def _load_task_scoped(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    request_id: str | None,
) -> Task:
    """Load a task for a task-scoped tool, enforcing channel isolation.

    A task from the other channel is reported as `task_not_found` (never leaked)
    and audited as `security.cross_channel_attempt` (security-model.md isolation
    section). Because the dispatcher rolls back its whole transaction on denial,
    the audit event is written in its own committed transaction and survives the
    rollback (api-contract.md:270).
    """
    try:
        task_uuid = uuid.UUID(task_id)
    except ValueError as error:
        raise ApiError("invalid_input", details={"fields": [{"path": "task_id", "message": "not a UUID"}]}) from error
    task = session.get(Task, task_uuid)
    if task is None:
        raise ApiError("task_not_found")
    if task.channel_key != channel_key:
        append_denial_audit_event(
            _denial_session_factory(session),
            keys=settings.audit_keys(),
            key_version=settings.audit_hmac_key_version,
            action="security.cross_channel_attempt",
            outcome="denied",
            surface="mcp",
            request_id=request_id,
            principal_id=principal_id,
            principal_role=role,
            channel_key=channel_key,
            task_id=task.id,
            resource_type="task",
            resource_id=str(task.id),
            details={"requested_channel": channel_key, "task_channel": task.channel_key},
        )
        raise ApiError("task_not_found")
    if task.assigned_agent_key != agent_key:
        raise ApiError("task_not_found")
    return task


def _require_status(task: Task, allowed: tuple[str, ...]) -> None:
    if task.status not in allowed:
        raise ApiError("invalid_transition", details={"task_status": task.status})


def _open_blockers(session: Session, task_id: uuid.UUID) -> list[Blocker]:
    return list(
        session.execute(select(Blocker).where(Blocker.task_id == task_id, Blocker.status == "open")).scalars()
    )


def _latest_progress(session: Session, task_id: uuid.UUID) -> dict[str, Any] | None:
    report = session.execute(
        select(ProgressReport).where(ProgressReport.task_id == task_id).order_by(ProgressReport.sequence.desc()).limit(1)
    ).scalar_one_or_none()
    if report is None:
        return None
    return {
        "sequence": report.sequence,
        "summary": report.summary,
        "percent": report.percent,
        "created_at": _iso(report.created_at),
    }


def _latest_test_result(session: Session, task_id: uuid.UUID) -> dict[str, Any] | None:
    row = session.execute(
        select(TestResult).where(TestResult.task_id == task_id).order_by(TestResult.created_at.desc()).limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "id": str(row.id),
        "result": row.result,
        "counts": {
            "total": row.tests_total,
            "passed": row.tests_passed,
            "failed": row.tests_failed,
            "skipped": row.tests_skipped,
            "errors": row.tests_errors,
        },
        "commit_sha": row.commit_sha,
        "created_at": _iso(row.created_at),
    }


def _task_view(session: Session, task: Task) -> dict[str, Any]:
    blockers = _open_blockers(session, task.id)
    return {
        "id": str(task.id),
        "channel": task.channel_key,
        "title": task.title,
        "description": task.description,
        "acceptance_criteria": task.acceptance_criteria,
        "priority": task.priority,
        "status": task.status,
        "assigned_agent": task.assigned_agent_key,
        "blocked": len(blockers) > 0,
        "created_at": _iso(task.created_at),
        "assigned_at": _iso(task.assigned_at),
        "started_at": _iso(task.started_at),
        "last_progress": _latest_progress(session, task.id),
        "open_blockers": [
            {"id": str(blocker.id), "severity": blocker.severity, "needs": blocker.needs, "summary": blocker.summary}
            for blocker in blockers
        ],
        "latest_test_result": _latest_test_result(session, task.id),
    }


# ---------------------------------------------------------------------------
# 3.5 get_next_task


def claim_next_task(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    idempotency_key: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """api-contract.md 3.5 behaviour, steps 1-4."""
    now = _now()

    in_progress = session.execute(
        select(Task).where(
            Task.assigned_agent_key == agent_key,
            Task.channel_key == channel_key,
            Task.status == "in_progress",
        )
    ).scalar_one_or_none()
    if in_progress is not None:
        in_progress.updated_at = now
        _touch_agent(session, agent_key)
        open_blockers = _open_blockers(session, in_progress.id)
        return {
            "agent": agent_key,
            "claimed": False,
            "agent_state": "blocked" if open_blockers else "working",
            "task": _task_view(session, in_progress),
        }

    in_review = session.execute(
        select(Task)
        .where(
            Task.assigned_agent_key == agent_key,
            Task.channel_key == channel_key,
            Task.status == "review",
        )
        .limit(1)
    ).scalar_one_or_none()
    if in_review is not None:
        _touch_agent(session, agent_key)
        open_blockers = _open_blockers(session, in_review.id)
        return {
            "agent": agent_key,
            "claimed": False,
            "agent_state": "blocked" if open_blockers else "waiting_review",
            "task": None,
        }

    claimed_id = session.execute(
        text(
            """
            UPDATE tasks
            SET status = 'in_progress', started_at = COALESCE(started_at, now()),
                version = version + 1, updated_at = now()
            WHERE id = (
                SELECT id FROM tasks
                WHERE channel_key = :channel_key
                  AND assigned_agent_key = :agent_key
                  AND status = 'assigned'
                ORDER BY priority DESC, created_at ASC, id ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING id
            """
        ),
        {"channel_key": channel_key, "agent_key": agent_key},
    ).scalar_one_or_none()

    if claimed_id is None:
        _touch_agent(session, agent_key)
        return {"agent": agent_key, "claimed": False, "agent_state": "idle", "task": None}

    task = session.get(Task, claimed_id)
    session.add(TaskEvent(task_id=task.id, event_type="task_claimed", payload={"agent": agent_key}))
    _touch_agent(session, agent_key)
    return {"agent": agent_key, "claimed": True, "agent_state": "working", "task": _task_view(session, task)}


# ---------------------------------------------------------------------------
# 3.6 submit_progress


def submit_progress(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    summary: str,
    percent: int | None = None,
    branch: str | None = None,
    commit_sha: str | None = None,
    files_touched: list[str] | None = None,
    tests_run: str | None = None,
    next_step: str | None = None,
    idempotency_key: str,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    task = _load_task_scoped(
        session, settings,
        principal_id=principal_id, role=role, agent_key=agent_key,
        channel_key=channel_key, task_id=task_id, request_id=request_id,
    )
    _require_status(task, ("in_progress",))

    sequence = (
        session.execute(
            select(ProgressReport.sequence)
            .where(ProgressReport.task_id == task.id)
            .order_by(ProgressReport.sequence.desc())
            .limit(1)
        ).scalar_one_or_none()
        or 0
    ) + 1

    report = ProgressReport(
        task_id=task.id,
        agent_key=agent_key,
        sequence=sequence,
        summary=summary,
        percent=percent,
        branch=branch,
        commit_sha=commit_sha,
        files_touched=files_touched or [],
        tests_run=tests_run,
        next_step=next_step,
    )
    session.add(report)
    task.updated_at = now
    task.version += 1
    session.add(
        TaskEvent(
            task_id=task.id,
            event_type="progress_submitted",
            payload={"sequence": sequence, "percent": percent},
        )
    )
    _touch_agent(session, agent_key)
    session.flush()
    return {
        "progress": {
            "id": str(report.id),
            "task_id": str(task.id),
            "sequence": sequence,
            "recorded_at": _iso(report.created_at),
        },
        "task": {
            "id": str(task.id),
            "status": task.status,
            "version": task.version,
            "last_progress_at": _iso(task.updated_at),
        },
    }


# ---------------------------------------------------------------------------
# 3.7 submit_test_results


def submit_test_results(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    command: str,
    result: str,
    counts: dict[str, int],
    exit_code: int | None = None,
    duration_seconds: float | None = None,
    commit_sha: str | None = None,
    log_excerpt: str | None = None,
    artifact_refs: list[str] | None = None,
    idempotency_key: str,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    task = _load_task_scoped(
        session, settings,
        principal_id=principal_id, role=role, agent_key=agent_key,
        channel_key=channel_key, task_id=task_id, request_id=request_id,
    )
    _require_status(task, ("in_progress", "review"))

    total = counts["total"]
    passed = counts["passed"]
    failed = counts["failed"]
    skipped = counts["skipped"]
    errors = counts["errors"]
    if total != passed + failed + skipped + errors:
        raise ApiError(
            "invalid_input",
            details={"fields": [{"path": "counts", "message": "total must equal passed + failed + skipped + errors"}]},
        )
    if result == "passed" and (failed > 0 or errors > 0):
        raise ApiError("invalid_input", details={"fields": [{"path": "result", "message": "passed requires failed = 0 and errors = 0"}]})
    if result == "passed" and exit_code is not None and exit_code != 0:
        raise ApiError("invalid_input", details={"fields": [{"path": "exit_code", "message": "passed requires exit_code = 0"}]})
    if result == "failed" and failed < 1:
        raise ApiError("invalid_input", details={"fields": [{"path": "result", "message": "failed requires failed >= 1"}]})
    if result == "failed" and exit_code is not None and exit_code == 0:
        raise ApiError("invalid_input", details={"fields": [{"path": "exit_code", "message": "failed requires a non-zero exit_code"}]})
    if result == "error" and errors < 1:
        raise ApiError("invalid_input", details={"fields": [{"path": "result", "message": "error requires errors >= 1"}]})
    if result == "error" and exit_code is not None and exit_code == 0:
        raise ApiError("invalid_input", details={"fields": [{"path": "exit_code", "message": "error requires a non-zero exit_code"}]})

    row = TestResult(
        task_id=task.id,
        agent_key=agent_key,
        command=command,
        result=result,
        exit_code=exit_code,
        tests_total=total,
        tests_passed=passed,
        tests_failed=failed,
        tests_skipped=skipped,
        tests_errors=errors,
        duration_seconds=duration_seconds,
        commit_sha=commit_sha,
        log_excerpt=_redact_excerpt(log_excerpt),
        artifact_refs=artifact_refs or [],
    )
    session.add(row)
    task.updated_at = now
    task.version += 1
    session.add(TaskEvent(task_id=task.id, event_type="test_results_submitted", payload={"result": result, "total": total}))
    _touch_agent(session, agent_key)
    session.flush()
    return {
        "test_result": {
            "id": str(row.id),
            "task_id": str(task.id),
            "result": result,
            "recorded_at": _iso(row.created_at),
        },
        "task": {
            "id": str(task.id),
            "status": task.status,
            "version": task.version,
        },
    }


# ---------------------------------------------------------------------------
# 3.8 request_code_review


def request_code_review(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    summary: str,
    repository: str,
    commit_sha: str,
    branch: str | None = None,
    files: list[str] | None = None,
    idempotency_key: str,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    task = _load_task_scoped(
        session, settings,
        principal_id=principal_id, role=role, agent_key=agent_key,
        channel_key=channel_key, task_id=task_id, request_id=request_id,
    )
    _require_status(task, ("in_progress",))

    if session.execute(
        select(Review.id).where(Review.task_id == task.id, Review.status == "requested").limit(1)
    ).scalar_one_or_none() is not None:
        raise ApiError("conflict", details={"reason": "review_already_open"})
    if _open_blockers(session, task.id):
        raise ApiError("conflict", details={"reason": "open_blocker"})
    if session.execute(
        select(TestResult.id).where(TestResult.task_id == task.id, TestResult.commit_sha == commit_sha).limit(1)
    ).scalar_one_or_none() is None:
        raise ApiError("conflict", details={"reason": "tests_not_recorded_for_commit", "commit_sha": commit_sha})

    review = Review(
        task_id=task.id,
        requested_by_principal_id=principal_id,
        submitted_by_agent_key=agent_key,
        summary=summary,
        repository=repository,
        branch=branch,
        commit_sha=commit_sha,
        files=files or [],
    )
    session.add(review)
    task.status = "review"
    task.review_requested_at = now
    task.updated_at = now
    task.version += 1
    session.add(
        TaskEvent(task_id=task.id, event_type="review_requested", payload={"review_id": str(review.id), "commit_sha": commit_sha})
    )
    _touch_agent(session, agent_key)
    session.flush()
    return {
        "review": {
            "id": str(review.id),
            "task_id": str(task.id),
            "status": review.status,
            "repository": review.repository,
            "commit_sha": review.commit_sha,
            "branch": review.branch,
            "summary": review.summary,
            "created_at": _iso(review.created_at),
        },
        "task": {
            "id": str(task.id),
            "status": task.status,
            "version": task.version,
            "review_requested_at": _iso(task.review_requested_at),
        },
    }


# ---------------------------------------------------------------------------
# 3.9 report_blocker


def report_blocker(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    severity: str,
    needs: str,
    summary: str,
    details: str | None = None,
    idempotency_key: str,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    task = _load_task_scoped(
        session, settings,
        principal_id=principal_id, role=role, agent_key=agent_key,
        channel_key=channel_key, task_id=task_id, request_id=request_id,
    )
    _require_status(task, ("in_progress", "review"))

    blocker = Blocker(
        task_id=task.id,
        agent_key=agent_key,
        severity=severity,
        needs=needs,
        summary=summary,
        details=details,
    )
    session.add(blocker)
    task.updated_at = now
    task.version += 1
    session.add(
        TaskEvent(task_id=task.id, event_type="blocker_reported", payload={"blocker_id": str(blocker.id), "severity": severity, "needs": needs})
    )
    _touch_agent(session, agent_key)
    session.flush()
    return {
        "blocker": {
            "id": str(blocker.id),
            "task_id": str(task.id),
            "status": blocker.status,
            "severity": severity,
            "needs": needs,
            "created_at": _iso(blocker.created_at),
        },
        "task": {
            "id": str(task.id),
            "status": task.status,
            "blocked": True,
            "version": task.version,
        },
    }


# ---------------------------------------------------------------------------
# 3.10 request_approval


def _approval_fingerprint(settings: Settings, task: Task, arguments: dict[str, Any]) -> str:
    """HMAC-SHA-256 over the canonical target identity (api-contract.md 3.10).

    Absent fields are canonicalised as JSON null. The key is the approval
    fingerprint key, separate from the audit HMAC key.
    """
    canonical = json.dumps(
        {
            "task_id": str(task.id),
            "action_type": arguments["action_type"],
            "repository": arguments["repository"],
            "branch": arguments.get("branch"),
            "target_branch": arguments.get("target_branch"),
            "environment": arguments.get("environment"),
            "commit_sha": arguments.get("commit_sha"),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    key = settings.approval_fingerprint_keys()[settings.approval_fingerprint_key_version]
    return hmac.new(key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _approved_review_id(session: Session, task: Task, repository: str, commit_sha: str) -> uuid.UUID | None:
    return session.execute(
        select(Review.id).where(
            Review.task_id == task.id,
            Review.repository == repository,
            Review.commit_sha == commit_sha,
            Review.status == "approved",
        )
    ).scalar_one_or_none()


def _unexpired_merge_approval_id(session: Session, task: Task, repository: str, commit_sha: str, now: datetime) -> uuid.UUID | None:
    return session.execute(
        select(Approval.id).where(
            Approval.task_id == task.id,
            Approval.action_type == "git_merge",
            Approval.repository == repository,
            Approval.commit_sha == commit_sha,
            Approval.status.in_(("approved", "consumed")),
            Approval.expires_at > now,
        )
    ).scalar_one_or_none()


def _open_approval_id(session: Session, task: Task, action_type: str, fingerprint: str, now: datetime) -> uuid.UUID | None:
    return session.execute(
        select(Approval.id).where(
            Approval.task_id == task.id,
            Approval.action_type == action_type,
            Approval.target_fingerprint == fingerprint,
            (Approval.status == "pending") | ((Approval.status == "approved") & (Approval.expires_at > now)),
        )
    ).scalar_one_or_none()


def request_approval(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str,
    channel_key: str,
    task_id: str,
    action_type: str,
    repository: str,
    branch: str | None = None,
    target_branch: str | None = None,
    environment: str | None = None,
    commit_sha: str | None = None,
    justification: str,
    plan_summary: str,
    idempotency_key: str,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    task = _load_task_scoped(
        session, settings,
        principal_id=principal_id, role=role, agent_key=agent_key,
        channel_key=channel_key, task_id=task_id, request_id=request_id,
    )

    arguments = {
        "action_type": action_type,
        "repository": repository,
        "branch": branch,
        "target_branch": target_branch,
        "environment": environment,
        "commit_sha": commit_sha,
    }

    if action_type == "git_commit":
        _require_status(task, ("in_progress",))
        if not branch:
            raise ApiError("invalid_input", details={"fields": [{"path": "branch", "message": "git_commit requires branch"}]})
        if target_branch or environment:
            raise ApiError("invalid_input", details={"fields": [{"path": "target_branch", "message": "git_commit forbids target_branch and environment"}]})
    elif action_type in ("git_merge", "deploy"):
        _require_status(task, ("completed",))
        if action_type == "git_merge":
            if not (branch and target_branch and commit_sha):
                raise ApiError("invalid_input", details={"fields": [{"path": "branch", "message": "git_merge requires branch, target_branch and commit_sha"}]})
            if environment:
                raise ApiError("invalid_input", details={"fields": [{"path": "environment", "message": "git_merge forbids environment"}]})
            if branch == target_branch:
                raise ApiError("invalid_input", details={"fields": [{"path": "target_branch", "message": "target_branch must differ from branch"}]})
        else:
            if not (repository and commit_sha and environment):
                raise ApiError("invalid_input", details={"fields": [{"path": "environment", "message": "deploy requires repository, commit_sha and environment"}]})
            if target_branch:
                raise ApiError("invalid_input", details={"fields": [{"path": "target_branch", "message": "deploy forbids target_branch"}]})
        if _approved_review_id(session, task, repository, commit_sha) is None:
            raise ApiError("review_required")
        if action_type == "deploy" and _unexpired_merge_approval_id(session, task, repository, commit_sha, now) is None:
            raise ApiError("conflict", details={"reason": "merge_approval_required"})
    else:  # pragma: no cover - schema enum prevents this
        raise ApiError("invalid_input", details={"fields": [{"path": "action_type", "message": "unknown action_type"}]})

    fingerprint = _approval_fingerprint(settings, task, arguments)
    duplicate_id = _open_approval_id(session, task, action_type, fingerprint, now)
    if duplicate_id is not None:
        raise ApiError("conflict", details={"reason": "approval_already_open", "existing_approval_id": str(duplicate_id)})

    ttl_hours = min(settings.approval_default_ttl_hours, settings.approval_max_ttl_hours)
    expires_at = now + timedelta(hours=ttl_hours)
    approval = Approval(
        task_id=task.id,
        requested_by_principal_id=principal_id,
        agent_key=agent_key,
        action_type=action_type,
        repository=repository,
        branch=branch,
        target_branch=target_branch,
        environment=environment,
        commit_sha=commit_sha,
        justification=justification,
        plan_summary=plan_summary,
        target_fingerprint=fingerprint,
        fingerprint_key_version=settings.approval_fingerprint_key_version,
        review_id=_approved_review_id(session, task, repository, commit_sha) if action_type != "git_commit" else None,
        expires_at=expires_at,
    )
    session.add(approval)
    task.updated_at = now
    task.version += 1
    session.add(
        TaskEvent(task_id=task.id, event_type="approval_requested", payload={"approval_id": str(approval.id), "action_type": action_type})
    )
    _touch_agent(session, agent_key)
    session.flush()
    return {
        "approval": {
            "id": str(approval.id),
            "task_id": str(task.id),
            "action_type": action_type,
            "status": approval.status,
            "repository": approval.repository,
            "branch": approval.branch,
            "target_branch": approval.target_branch,
            "environment": approval.environment,
            "commit_sha": approval.commit_sha,
            "review_id": str(approval.review_id) if approval.review_id else None,
            "prior_approval_id": str(approval.prior_approval_id) if approval.prior_approval_id else None,
            "target_fingerprint": approval.target_fingerprint,
            "requested_at": _iso(approval.created_at),
            "expires_at": _iso(expires_at),
            "decided_at": None,
            "decision_note": None,
            "consumed_at": None,
        },
        "task": {
            "id": str(task.id),
            "status": task.status,
            "version": task.version,
        },
    }


# ---------------------------------------------------------------------------
# 3.4 get_agent_status


def _status_counts(session: Session, channel_key: str) -> dict[str, int]:
    counts = {status: 0 for status in TASK_STATUSES}
    for (status,) in session.execute(select(Task.status).where(Task.channel_key == channel_key)):
        counts[status] += 1
    return counts


def _agent_state(session: Session, agent: Agent, now: datetime, settings: Settings) -> str:
    active_status = session.execute(
        select(Task.status)
        .where(
            Task.assigned_agent_key == agent.agent_key,
            Task.channel_key == agent.channel_key,
            Task.status.in_(("in_progress", "review")),
        )
        .limit(1)
    ).scalar_one_or_none()
    if active_status == "in_progress":
        return "working"
    if active_status == "review":
        return "waiting_review"
    offline_after = timedelta(seconds=settings.agent_offline_after_seconds)
    if agent.last_seen_at is not None and now - agent.last_seen_at > offline_after:
        return "offline"
    return "idle"


def _current_task_view(session: Session, agent: Agent) -> dict[str, Any] | None:
    task = session.execute(
        select(Task)
        .where(
            Task.assigned_agent_key == agent.agent_key,
            Task.channel_key == agent.channel_key,
            Task.status.in_(("in_progress", "review")),
        )
        .limit(1)
    ).scalar_one_or_none()
    if task is None:
        return None
    return {
        "id": str(task.id),
        "title": task.title,
        "status": task.status,
        "priority": task.priority,
        "blocked": len(_open_blockers(session, task.id)) > 0,
        "started_at": _iso(task.started_at),
        "review_requested_at": _iso(task.review_requested_at),
    }


def _channel_progress(session: Session, channel_key: str) -> list[dict[str, Any]]:
    rows = session.execute(
        select(ProgressReport)
        .where(ProgressReport.task_id.in_(select(Task.id).where(Task.channel_key == channel_key)))
        .order_by(ProgressReport.created_at.desc(), ProgressReport.id.desc())
        .limit(_LIST_CAP)
    ).scalars().all()
    return [
        {
            "task_id": str(row.task_id),
            "sequence": row.sequence,
            "summary": row.summary,
            "percent": row.percent,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ]


def _channel_events(session: Session, channel_key: str) -> list[dict[str, Any]]:
    rows = session.execute(
        select(TaskEvent)
        .where(TaskEvent.task_id.in_(select(Task.id).where(Task.channel_key == channel_key)))
        .order_by(TaskEvent.created_at.desc(), TaskEvent.id.desc())
        .limit(_LIST_CAP)
    ).scalars().all()
    return [
        {"task_id": str(row.task_id), "event_type": row.event_type, "created_at": _iso(row.created_at)}
        for row in rows
    ]


def _agent_entry(session: Session, agent: Agent, now: datetime, settings: Settings) -> dict[str, Any]:
    channel_key = agent.channel_key
    return {
        "agent": agent.agent_key,
        "channel": channel_key,
        "display_name": agent.display_name,
        "state": _agent_state(session, agent, now, settings),
        "last_seen_at": _iso(agent.last_seen_at),
        "current_task": _current_task_view(session, agent),
        "task_counts": _status_counts(session, channel_key),
        "recent_progress": _channel_progress(session, channel_key),
        "recent_events": _channel_events(session, channel_key),
        "open_blockers": [
            {
                "id": str(blocker.id),
                "task_id": str(blocker.task_id),
                "severity": blocker.severity,
                "needs": blocker.needs,
                "summary": blocker.summary,
                "created_at": _iso(blocker.created_at),
            }
            for blocker in session.execute(
                select(Blocker)
                .where(
                    Blocker.status == "open",
                    Blocker.task_id.in_(select(Task.id).where(Task.channel_key == channel_key)),
                )
                .order_by(Blocker.created_at.desc(), Blocker.id.desc())
                .limit(_LIST_CAP)
            ).scalars()
        ],
        "open_reviews": [
            {
                "id": str(review.id),
                "task_id": str(review.task_id),
                "commit_sha": review.commit_sha,
                "status": review.status,
                "created_at": _iso(review.created_at),
            }
            for review in session.execute(
                select(Review)
                .where(
                    Review.status == "requested",
                    Review.task_id.in_(select(Task.id).where(Task.channel_key == channel_key)),
                )
                .order_by(Review.created_at.desc(), Review.id.desc())
                .limit(_LIST_CAP)
            ).scalars()
        ],
        "approvals": [
            {
                "id": str(approval.id),
                "task_id": str(approval.task_id),
                "action_type": approval.action_type,
                "status": approval.status,
                "commit_sha": approval.commit_sha,
                "environment": approval.environment,
                "expires_at": _iso(approval.expires_at),
            }
            for approval in session.execute(
                select(Approval)
                .where(
                    Approval.agent_key == agent.agent_key,
                    Approval.status.in_(("pending", "approved")),
                )
                .order_by(Approval.created_at.desc(), Approval.id.desc())
                .limit(_LIST_CAP)
            ).scalars()
        ],
    }


def get_agent_status(
    session: Session,
    settings: Settings,
    *,
    principal_id: uuid.UUID,
    role: str,
    agent_key: str | None,
    channel_key: str | None,
    agent_filter: str | None,
    request_id: str | None,
) -> dict[str, Any]:
    now = _now()
    if role == "coordinator":
        keys = [agent_filter] if agent_filter else list(CHANNELS)
    else:
        if agent_filter is not None and agent_filter != agent_key:
            raise ApiError("agent_scope_denied")
        keys = [agent_key]

    agents: list[dict[str, Any]] = []
    for key in keys:
        agent = session.get(Agent, key)
        if agent is not None:
            agents.append(_agent_entry(session, agent, now, settings))
    _touch_agent(session, agent_key if role != "coordinator" else None)
    return {"generated_at": _iso(now), "agents": agents}
