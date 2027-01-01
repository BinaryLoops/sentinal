"""Recovery plan step-DAG validation, ordering and runtime transitions.

Pure functions over plain step dicts:
``{"step_key", "name", "depends_on": [...], "expected_duration_minutes",
"optional": bool, "order": int}``.
"""

from __future__ import annotations

from collections import deque
from decimal import ROUND_HALF_UP, Decimal

REQUIRED_STEP_FIELDS = ("step_key", "name")
STEP_STATUSES = frozenset(
    {"pending", "ready", "in_progress", "completed", "failed", "skipped", "blocked"}
)
TERMINAL_STEP_STATUSES = frozenset({"completed", "failed", "skipped"})
STEP_OUTCOMES = frozenset({"completed", "failed", "skipped"})


def _error(code: str, message: str, **extra) -> dict:
    return {"code": code, "message": message, **extra}


def _enum_value(value):
    return value.value if hasattr(value, "value") else value


def _depends_on(step: dict) -> list[str]:
    return list(step.get("depends_on") or [])


def _round1(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def validate_plan_steps(steps: list[dict]) -> list[dict]:
    """Return a list of field-specific validation errors (empty when valid)."""
    errors: list[dict] = []
    if not isinstance(steps, list):
        return [_error("invalid_steps", "steps must be a list", field="steps")]
    keys: dict[str, int] = {}
    orders: dict[int, str] = {}
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(
                _error("invalid_step", f"step at index {index} is not an object", field=f"steps[{index}]")
            )
            continue
        key = step.get("step_key")
        for field_name in REQUIRED_STEP_FIELDS:
            value = step.get(field_name)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append(
                    _error(
                        "missing_required_field",
                        f"step at index {index} is missing '{field_name}'",
                        field=field_name,
                        step_key=key,
                    )
                )
        if isinstance(key, str) and key.strip():
            if key in keys:
                errors.append(
                    _error(
                        "duplicate_step_key",
                        f"duplicate step_key '{key}'",
                        field="step_key",
                        step_key=key,
                    )
                )
            else:
                keys[key] = index
        order = step.get("order")
        if order is not None:
            if isinstance(order, bool) or not isinstance(order, int):
                errors.append(
                    _error(
                        "invalid_order",
                        f"step '{key}' order must be an integer",
                        field="order",
                        step_key=key,
                    )
                )
            elif order in orders:
                errors.append(
                    _error(
                        "duplicate_order",
                        f"duplicate order {order} for steps '{orders[order]}' and '{key}'",
                        field="order",
                        step_key=key,
                    )
                )
            else:
                orders[order] = str(key)
        duration = step.get("expected_duration_minutes")
        if duration is not None and (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or duration < 0
        ):
            errors.append(
                _error(
                    "invalid_duration",
                    f"step '{key}' expected_duration_minutes must be >= 0",
                    field="expected_duration_minutes",
                    step_key=key,
                )
            )
        dependencies = step.get("depends_on") or []
        if not isinstance(dependencies, list):
            errors.append(
                _error(
                    "invalid_depends_on",
                    f"step '{key}' depends_on must be a list",
                    field="depends_on",
                    step_key=key,
                )
            )
            continue
        for dependency in dependencies:
            if dependency == key:
                errors.append(
                    _error(
                        "self_dependency",
                        f"step '{key}' depends on itself",
                        field="depends_on",
                        step_key=key,
                    )
                )
            elif dependency not in keys and not any(
                other.get("step_key") == dependency
                for other in steps
                if isinstance(other, dict)
            ):
                errors.append(
                    _error(
                        "unknown_dependency",
                        f"step '{key}' depends on unknown step '{dependency}'",
                        field="depends_on",
                        step_key=key,
                    )
                )
    if not errors:
        cycle_nodes = _cycle_nodes(steps)
        if cycle_nodes:
            errors.append(
                _error(
                    "dependency_cycle",
                    "dependency cycle involving: " + ", ".join(cycle_nodes),
                    field="depends_on",
                    step_keys=cycle_nodes,
                )
            )
    return errors


def _cycle_nodes(steps: list[dict]) -> list[str] | None:
    keys = {step["step_key"] for step in steps}
    indegree = {key: 0 for key in keys}
    dependents: dict[str, list[str]] = {key: [] for key in keys}
    for step in steps:
        for dependency in _depends_on(step):
            if dependency in keys:
                indegree[step["step_key"]] += 1
                dependents[dependency].append(step["step_key"])
    queue = deque(sorted(key for key, degree in indegree.items() if degree == 0))
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for nxt in dependents[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited == len(keys):
        return None
    return sorted(key for key, degree in indegree.items() if degree > 0)


def topological_order(steps: list[dict]) -> list[dict]:
    """Kahn's algorithm with deterministic ordering by (order, step_key)."""
    errors = validate_plan_steps(steps)
    if errors:
        raise ValueError(
            "invalid_recovery_plan: " + "; ".join(error["message"] for error in errors)
        )
    by_key = {step["step_key"]: step for step in steps}
    indegree = {key: 0 for key in by_key}
    dependents: dict[str, list[str]] = {key: [] for key in by_key}
    for step in steps:
        for dependency in _depends_on(step):
            indegree[step["step_key"]] += 1
            dependents[dependency].append(step["step_key"])

    def sort_key(key: str) -> tuple:
        order = by_key[key].get("order")
        return (0 if order is None else order, key)

    ready = sorted((key for key, degree in indegree.items() if degree == 0), key=sort_key)
    ordered: list[dict] = []
    while ready:
        key = ready.pop(0)
        ordered.append(by_key[key])
        for nxt in dependents[key]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=sort_key)
    return ordered


def planned_rto_minutes(steps: list[dict]) -> float | None:
    """Longest dependency path weighted by expected_duration_minutes."""
    ordered = topological_order(steps)
    if not ordered:
        return 0.0
    durations: dict[str, float] = {}
    for step in ordered:
        key = step["step_key"]
        own = float(step.get("expected_duration_minutes") or 0)
        best_dependency = max(
            (durations.get(dep, 0.0) for dep in _depends_on(step)), default=0.0
        )
        durations[key] = best_dependency + own
    return _round1(max(durations.values(), default=0.0))


def ready_step_keys(
    steps: list[dict], statuses: dict[str, str]
) -> list[str]:
    """Pending steps whose dependencies are all completed, plus blocked detection."""
    ready: list[str] = []
    for step in sorted(steps, key=lambda s: (s.get("order") is None, s.get("order") or 0, s["step_key"])):
        key = step["step_key"]
        if statuses.get(key, "pending") not in {"pending", "blocked"}:
            continue
        dependency_states = [statuses.get(dep, "pending") for dep in _depends_on(step)]
        if any(state == "failed" for state in dependency_states):
            continue
        if any(state not in {"completed", "skipped"} for state in dependency_states):
            continue
        ready.append(key)
    return ready


def blocked_step_keys(
    steps: list[dict], statuses: dict[str, str]
) -> list[str]:
    blocked: set[str] = set()
    changed = True
    while changed:
        changed = False
        for step in steps:
            key = step["step_key"]
            if statuses.get(key, "pending") not in {"pending", "blocked"} or key in blocked:
                continue
            if any(
                statuses.get(dep, "pending") == "failed" or dep in blocked
                for dep in _depends_on(step)
            ):
                blocked.add(key)
                changed = True
    return sorted(blocked)


def propagate_readiness(
    steps: list[dict], statuses: dict[str, str]
) -> dict[str, str]:
    """Return a new status map with newly-ready/blocked pending steps updated."""
    updated = dict(statuses)
    for key in blocked_step_keys(steps, updated):
        if updated.get(key, "pending") == "pending":
            updated[key] = "blocked"
    for key in ready_step_keys(steps, updated):
        if updated.get(key, "pending") == "pending":
            updated[key] = "ready"
    return updated


def _execution_status(steps: list[dict], statuses: dict[str, str]) -> str:
    required = [step for step in steps if not step.get("optional")]
    if any(
        statuses.get(step["step_key"], "pending") == "failed" for step in required
    ):
        return "failed"
    if steps and all(
        statuses.get(step["step_key"], "pending") in TERMINAL_STEP_STATUSES
        for step in steps
    ):
        return "completed"
    return "running"


def apply_step_outcome(
    steps: list[dict],
    statuses: dict[str, str],
    step_key: str,
    outcome: str,
) -> dict:
    """Record a step outcome and recompute readiness and the execution status."""
    step = next((s for s in steps if s["step_key"] == step_key), None)
    if step is None:
        raise KeyError(f"Unknown step '{step_key}'")
    normalized = _enum_value(outcome)
    if normalized not in STEP_OUTCOMES:
        raise ValueError(f"Invalid step outcome '{normalized}'")
    updated = dict(statuses)
    updated[step_key] = normalized
    updated = propagate_readiness(steps, updated)
    execution_status = _execution_status(steps, updated)
    return {
        "step_status": normalized,
        "step_statuses": updated,
        "ready_steps": sorted(
            key for key, state in updated.items() if state == "ready"
        ),
        "blocked_steps": sorted(
            key for key, state in updated.items() if state == "blocked"
        ),
        "execution_status": execution_status,
        "failed_optional_steps": sorted(
            s["step_key"]
            for s in steps
            if s.get("optional") and updated.get(s["step_key"]) == "failed"
        ),
        "failed_required_steps": sorted(
            s["step_key"]
            for s in steps
            if not s.get("optional") and updated.get(s["step_key"]) == "failed"
        ),
        "recovery_step_failed": any(
            state == "failed" for state in updated.values()
        ),
    }
