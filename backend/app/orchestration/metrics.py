"""Orchestrator observability computed from the persisted workflow ledger."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.enums import WorkflowRunStatus, WorkflowState
from app.models.orchestration import WorkflowDeadLetter, WorkflowRun, WorkflowTransition
from app.orchestration import runtime
from app.orchestration.coordinator import active_execution_count, coordination_snapshot
from app.orchestration.states import STATE_LABELS


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def collect_metrics(db: Session, *, now: datetime | None = None) -> dict:
    now = _utc(now) or datetime.now(timezone.utc)
    runs = db.scalars(select(WorkflowRun)).all()
    transitions = db.scalars(select(WorkflowTransition).order_by(WorkflowTransition.created_at.asc())).all()
    open_dead_letters = db.scalars(select(WorkflowDeadLetter).where(WorkflowDeadLetter.resolved_at.is_(None))).all()

    by_state: dict[str, int] = {state.value: 0 for state in WorkflowState}
    by_status: dict[str, int] = {status.value: 0 for status in WorkflowRunStatus}
    completed_durations: list[float] = []
    for run in runs:
        by_state[run.state.value] = by_state.get(run.state.value, 0) + 1
        by_status[run.status.value] = by_status.get(run.status.value, 0) + 1
        if run.status == WorkflowRunStatus.completed and run.started_at and run.finished_at:
            completed_durations.append((_utc(run.finished_at) - _utc(run.started_at)).total_seconds())

    stage_durations: dict[str, list[float]] = defaultdict(list)
    stage_durations_24h: dict[str, list[float]] = defaultdict(list)
    retries = 0
    rollbacks = 0
    escalations = 0
    cut = now - timedelta(hours=24)
    last_24h_actions = 0
    for t in transitions:
        created = _utc(t.created_at)
        if created and created >= cut:
            last_24h_actions += 1
        if t.action == "retry_scheduled":
            retries += 1
        if t.action == "rollback_requested":
            rollbacks += 1
        if t.to_state == WorkflowState.escalated.value:
            escalations += 1
        if t.duration_ms is not None and t.from_state and t.from_state == t.to_state:
            stage_durations[t.from_state].append(t.duration_ms / 1000.0)
            if created and created >= cut:
                stage_durations_24h[t.from_state].append(t.duration_ms / 1000.0)
        elif t.duration_ms is not None and t.from_state:
            stage_durations[t.from_state].append(t.duration_ms / 1000.0)
            if created and created >= cut:
                stage_durations_24h[t.from_state].append(t.duration_ms / 1000.0)

    finished = by_status.get("completed", 0) + by_status.get("failed", 0) + by_status.get("escalated", 0) + by_status.get("cancelled", 0)
    failed = by_status.get("failed", 0) + by_status.get("escalated", 0)
    queue_depth = int(
        db.scalar(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.status == WorkflowRunStatus.active,
                WorkflowRun.state != WorkflowState.detected,
            )
        )
        or 0
    )
    due_now = int(
        db.scalar(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.status == WorkflowRunStatus.active,
                WorkflowRun.next_run_at <= now,
            )
        )
        or 0
    )
    active_runs = by_status.get("active", 0)
    total_runs = len(runs)

    def latency_for(states: tuple[str, ...]) -> float | None:
        values: list[float] = []
        for state in states:
            values.extend(stage_durations.get(state, []))
        return _avg(values)

    stages = {
        state: {
            "label": STATE_LABELS.get(state, state),
            "avg_seconds": _avg(stage_durations.get(state, [])),
            "avg_seconds_24h": _avg(stage_durations_24h.get(state, [])),
            "samples": len(stage_durations.get(state, [])),
        }
        for state in WorkflowState
    }

    return {
        "generated_at": now.isoformat(),
        "totals": {
            "runs": total_runs,
            "active": active_runs,
            "completed": by_status.get("completed", 0),
            "failed": by_status.get("failed", 0),
            "escalated": by_status.get("escalated", 0),
            "cancelled": by_status.get("cancelled", 0),
            "finished": finished,
            "retries": retries,
            "escalations": escalations,
            "rollbacks_requested": rollbacks,
            "open_dead_letters": len(open_dead_letters),
        },
        "by_state": by_state,
        "by_status": by_status,
        "rates": {
            "completion_rate": round(by_status.get("completed", 0) / finished, 4) if finished else None,
            "failure_rate": round(failed / finished, 4) if finished else None,
            "escalation_rate": round(by_status.get("escalated", 0) / finished, 4) if finished else None,
            "automation_rate": automation_rate(db, now=now),
        },
        "durations": {
            "workflow_avg_seconds": _avg(completed_durations),
            "workflow_completed": len(completed_durations),
            "stages": stages,
        },
        "latencies": {
            "investigation_seconds": latency_for(("investigating",)),
            "planning_seconds": latency_for(("planning", "root_cause_identified")),
            "approval_wait_seconds": latency_for(("awaiting_approval",)),
            "execution_seconds": latency_for(("executing",)),
            "verification_seconds": latency_for(("verifying",)),
        },
        "queue": {
            "depth": queue_depth,
            "due_now": due_now,
            "active_executions": active_execution_count(db),
        },
        "activity": {"transitions_24h": last_24h_actions},
        "coordination": coordination_snapshot(db),
        "worker": runtime.snapshot(),
    }


def automation_rate(db: Session, *, now: datetime | None = None) -> float | None:
    now = _utc(now) or datetime.now(timezone.utc)
    completed = db.scalars(
        select(WorkflowRun).where(
            WorkflowRun.status == WorkflowRunStatus.completed,
            WorkflowRun.finished_at.is_not(None),
        )
    ).all()
    if not completed:
        return None
    automated = 0
    for run in completed:
        human = db.scalar(
            select(func.count(WorkflowTransition.id)).where(
                WorkflowTransition.run_id == run.id,
                WorkflowTransition.actor_email.notin_(("orchestrator", "system", "")),
            )
        )
        if not human:
            automated += 1
    return round(automated / len(completed), 4)


def health(db: Session, *, now: datetime | None = None) -> dict:
    now = _utc(now) or datetime.now(timezone.utc)
    snap = runtime.snapshot()
    open_dl = int(
        db.scalar(select(func.count(WorkflowDeadLetter.id)).where(WorkflowDeadLetter.resolved_at.is_(None))) or 0
    )
    overdue = int(
        db.scalar(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.status == WorkflowRunStatus.active,
                WorkflowRun.next_run_at < now - timedelta(minutes=15),
            )
        )
        or 0
    )
    last_tick = snap.get("last_tick_at")
    stale_worker = False
    if last_tick:
        try:
            stale_worker = (now - datetime.fromisoformat(str(last_tick))).total_seconds() > 300
        except ValueError:
            stale_worker = False
    issues: list[str] = []
    if open_dl:
        issues.append(f"{open_dl} unresolved dead letter(s) need an operator.")
    if overdue:
        issues.append(f"{overdue} active workflow(s) are overdue for their next step.")
    if snap.get("last_error"):
        issues.append(f"Last worker tick reported an error: {snap['last_error']}")
    return {
        "status": "attention" if issues else "healthy",
        "worker_running": bool(snap.get("worker_running")),
        "worker_stale": stale_worker,
        "last_tick_at": last_tick,
        "tick_count": snap.get("tick_count", 0),
        "open_dead_letters": open_dl,
        "overdue_workflows": overdue,
        "issues": issues,
    }
