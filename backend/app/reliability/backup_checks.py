"""Backup schedule, RPO, retention and verification checks.

Pure functions: a five-field cron parser (no external cron library), timezone
evaluation through ``zoneinfo``, and deterministic compliance arithmetic.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.reliability.constants import DEFAULT_GRACE_MINUTES

CRON_FIELDS = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day_of_month", 1, 31),
    ("month", 1, 12),
    ("day_of_week", 0, 7),
)
TERMINAL_RUN_STATUSES = frozenset(
    {"succeeded", "failed", "missed", "cancelled", "expired"}
)


class ScheduleValidationError(ValueError):
    code = "invalid_schedule"


class InvalidCronError(ScheduleValidationError):
    code = "invalid_cron"


class InvalidTimezoneError(ScheduleValidationError):
    code = "invalid_timezone"


def _enum_value(value):
    return value.value if hasattr(value, "value") else value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt_timezone.utc)
    return value.astimezone(dt_timezone.utc)


def _parse_field(name: str, spec: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    if spec == "":
        raise InvalidCronError(f"invalid_cron: empty {name} field")
    for part in spec.split(","):
        if part == "":
            raise InvalidCronError(f"invalid_cron: empty item in {name} field")
        base, _, step_text = part.partition("/")
        step = 1
        if "/" in part:
            if not step_text.isdigit() or int(step_text) <= 0:
                raise InvalidCronError(
                    f"invalid_cron: invalid step '{part}' in {name} field"
                )
            step = int(step_text)
        if base == "*":
            start, end = low, high
        elif "-" in base:
            start_text, _, end_text = base.partition("-")
            if not (start_text.isdigit() and end_text.isdigit()):
                raise InvalidCronError(
                    f"invalid_cron: invalid range '{part}' in {name} field"
                )
            start, end = int(start_text), int(end_text)
            if start > end:
                raise InvalidCronError(
                    f"invalid_cron: reversed range '{part}' in {name} field"
                )
        else:
            if not base.isdigit():
                raise InvalidCronError(
                    f"invalid_cron: invalid value '{part}' in {name} field"
                )
            start = int(base)
            end = high if "/" in part else start
        if start < low or end > high:
            raise InvalidCronError(
                f"invalid_cron: {name} value out of range {low}-{high} in '{part}'"
            )
        for value in range(start, end + 1, step):
            values.add(value)
    if not values:
        raise InvalidCronError(f"invalid_cron: empty {name} field")
    return values


def parse_cron(expression: str | None) -> dict[str, set[int]]:
    """Parse a five-field cron expression; raises InvalidCronError when invalid."""
    if expression is None:
        raise InvalidCronError("invalid_cron: expression is required")
    text = str(expression).strip()
    if not text:
        raise InvalidCronError("invalid_cron: expression is empty")
    if text.startswith("@"):
        raise InvalidCronError(
            f"invalid_cron: macros such as '{text}' are not supported"
        )
    parts = text.split()
    expected_fields = len(CRON_FIELDS)
    if len(parts) != expected_fields:
        raise InvalidCronError(
            f"invalid_cron: expected {expected_fields} fields, got {len(parts)}"
        )
    parsed: dict[str, set[int]] = {}
    for (name, low, high), spec in zip(CRON_FIELDS, parts):
        parsed[name] = _parse_field(name, spec, low, high)
    if 7 in parsed["day_of_week"]:
        parsed["day_of_week"].discard(7)
        parsed["day_of_week"].add(0)
    return parsed


def validate_timezone(name: str | None) -> ZoneInfo:
    if not name:
        raise InvalidTimezoneError("invalid_timezone: timezone is required")
    try:
        return ZoneInfo(str(name))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidTimezoneError(
            f"invalid_timezone: unknown timezone '{name}'"
        ) from exc


def validate_schedule(cron: str, timezone_name: str) -> dict[str, set[int]]:
    parsed = parse_cron(cron)
    validate_timezone(timezone_name)
    return parsed


def _day_matches(day: date, parsed: dict[str, set[int]]) -> bool:
    if day.month not in parsed["month"]:
        return False
    cron_weekday = (day.weekday() + 1) % 7  # cron: 0 = Sunday, 6 = Saturday
    dom_matches = day.day in parsed["day_of_month"]
    dow_matches = cron_weekday in parsed["day_of_week"]
    dom_restricted = parsed["day_of_month"] != set(range(1, 32))
    dow_restricted = parsed["day_of_week"] != set(range(0, 7))
    if dom_restricted and dow_restricted:
        # Standard cron: when both are restricted, either match qualifies.
        return dom_matches or dow_matches
    return dom_matches and dow_matches


def _local_candidate(tz: ZoneInfo, day: date, hour: int, minute: int) -> datetime | None:
    """Return the UTC datetime for a local wall time, or None in a DST gap."""
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz, fold=0)
    utc = local.astimezone(dt_timezone.utc)
    roundtrip = utc.astimezone(tz)
    if (
        roundtrip.year,
        roundtrip.month,
        roundtrip.day,
        roundtrip.hour,
        roundtrip.minute,
    ) != (day.year, day.month, day.day, hour, minute):
        return None  # non-existent local time (spring-forward gap)
    return utc


def next_occurrence(
    cron: str, timezone_name: str, after: datetime, *, max_days: int = 366 * 8
) -> datetime:
    """Next matching slot strictly after ``after`` (UTC aware)."""
    parsed = parse_cron(cron)
    tz = validate_timezone(timezone_name)
    after_utc = _as_utc(after)
    local_after = after_utc.astimezone(tz)
    start_day = local_after.date()
    hours = sorted(parsed["hour"])
    minutes = sorted(parsed["minute"])
    for offset in range(max_days + 1):
        day = start_day + timedelta(days=offset)
        if not _day_matches(day, parsed):
            continue
        for hour in hours:
            for minute in minutes:
                candidate = _local_candidate(tz, day, hour, minute)
                if candidate is None:
                    continue
                if candidate > after_utc:
                    return candidate
    raise ScheduleValidationError(
        "invalid_cron: no matching slot found within the search horizon"
    )


def next_expected_at(cron: str, timezone_name: str, now: datetime) -> datetime:
    return next_occurrence(cron, timezone_name, now)


def previous_occurrence(
    cron: str, timezone_name: str, before: datetime, *, max_days: int = 366 * 8
) -> datetime:
    parsed = parse_cron(cron)
    tz = validate_timezone(timezone_name)
    before_utc = _as_utc(before)
    local_before = before_utc.astimezone(tz)
    start_day = local_before.date()
    hours = sorted(parsed["hour"], reverse=True)
    minutes = sorted(parsed["minute"], reverse=True)
    for offset in range(max_days + 1):
        day = start_day - timedelta(days=offset)
        if not _day_matches(day, parsed):
            continue
        for hour in hours:
            for minute in minutes:
                candidate = _local_candidate(tz, day, hour, minute)
                if candidate is None:
                    continue
                if candidate < before_utc:
                    return candidate
    raise ScheduleValidationError(
        "invalid_cron: no matching slot found within the search horizon"
    )


def _run_scheduled_for(run: dict) -> datetime | None:
    value = run.get("scheduled_for")
    if value is None:
        return None
    return _as_utc(value) if isinstance(value, datetime) else None


def due_policies(policies: list[dict], now: datetime) -> list[dict]:
    """Active policies whose next expected slot is due within their grace window."""
    now_utc = _as_utc(now)
    due: list[dict] = []
    for policy in policies:
        if _enum_value(policy.get("status")) != "active":
            continue
        cron = policy.get("schedule_cron")
        tz_name = policy.get("schedule_timezone") or "UTC"
        if not cron:
            continue
        grace = int(policy.get("grace_minutes", DEFAULT_GRACE_MINUTES))
        scheduled = policy.get("next_expected_at")
        if scheduled is not None:
            slot = _as_utc(scheduled) if isinstance(scheduled, datetime) else None
        else:
            slot = next_occurrence(cron, tz_name, now_utc - timedelta(seconds=1))
        if slot is None:
            continue
        if now_utc < slot - timedelta(seconds=1):
            continue
        if now_utc > slot + timedelta(minutes=grace):
            continue
        due.append(
            {
                "policy_id": policy.get("id") or policy.get("policy_id"),
                "name": policy.get("name"),
                "scheduled_for": slot,
                "grace_minutes": grace,
                "state": "due",
            }
        )
    due.sort(key=lambda item: (item["scheduled_for"], str(item["policy_id"])))
    return due


def missed_slots(
    cron: str,
    timezone_name: str,
    grace_minutes: int,
    now: datetime,
    runs: list[dict],
    *,
    lookback_days: int = 14,
) -> list[datetime]:
    """Recent expected slots whose grace window passed without a started run."""
    now_utc = _as_utc(now)
    started_slots: set[datetime] = set()
    for run in runs:
        scheduled = _run_scheduled_for(run)
        if scheduled is not None and run.get("started_at") is not None:
            started_slots.add(scheduled)
    missed: list[datetime] = []
    cursor = now_utc
    horizon = now_utc - timedelta(days=lookback_days)
    while True:
        slot = previous_occurrence(cron, timezone_name, cursor + timedelta(seconds=1))
        if slot < horizon:
            break
        cursor = slot - timedelta(seconds=1)
        if slot + timedelta(minutes=grace_minutes) >= now_utc:
            continue
        if slot in started_slots:
            continue
        missed.append(slot)
    missed.sort()
    return missed


def is_missed(
    cron: str,
    timezone_name: str,
    grace_minutes: int,
    now: datetime,
    runs: list[dict],
) -> bool:
    return bool(missed_slots(cron, timezone_name, grace_minutes, now, runs, lookback_days=2))


def _run_success_time(run: dict) -> datetime | None:
    for key in ("consistent_point", "completed_at", "started_at"):
        value = run.get(key)
        if value is not None:
            return _as_utc(value) if isinstance(value, datetime) else None
    return None


def rpo_gaps(runs: list[dict], now: datetime) -> list[dict]:
    """Gaps (in minutes) between consecutive successful runs and from the newest to now."""
    now_utc = _as_utc(now)
    successful = [
        run for run in runs if _enum_value(run.get("status")) == "succeeded"
    ]
    points = sorted(
        (point, run) for run in successful if (point := _run_success_time(run)) is not None
    )
    gaps: list[dict] = []
    for index in range(1, len(points)):
        previous_time, _ = points[index - 1]
        current_time, current_run = points[index]
        gaps.append(
            {
                "from": previous_time,
                "to": current_time,
                "minutes": round((current_time - previous_time).total_seconds() / 60.0, 1),
                "source": "consistent_point"
                if current_run.get("consistent_point") is not None
                else "completed_at",
            }
        )
    if points:
        newest_time, newest_run = points[-1]
        gaps.append(
            {
                "from": newest_time,
                "to": now_utc,
                "minutes": round(max(0.0, (now_utc - newest_time).total_seconds() / 60.0), 1),
                "source": "consistent_point"
                if newest_run.get("consistent_point") is not None
                else "completed_at",
            }
        )
    return gaps


def evaluate_rpo(
    runs: list[dict], rpo_minutes: int, now: datetime
) -> dict:
    gaps = rpo_gaps(runs, now)
    successful = [
        run for run in runs if _enum_value(run.get("status")) == "succeeded"
    ]
    if not successful or not gaps:
        return {
            "rpo_minutes": rpo_minutes,
            "rpo_gap_minutes": None,
            "rpo_gap_source": None,
            "compliant": False,
            "gaps": gaps,
            "data_gaps": ["no_successful_backup_run"],
        }
    worst = max(gaps, key=lambda gap: gap["minutes"])
    newest = gaps[-1]
    return {
        "rpo_minutes": rpo_minutes,
        "rpo_gap_minutes": newest["minutes"],
        "rpo_gap_source": newest["source"],
        "worst_gap_minutes": worst["minutes"],
        "compliant": all(gap["minutes"] <= rpo_minutes for gap in gaps),
        "gaps": gaps,
        "data_gaps": [],
    }


def checksum_matches(expected: str | None, observed: str | None) -> bool:
    if not expected or not observed:
        return False
    return str(expected).strip().lower() == str(observed).strip().lower()


def evaluate_checksum_verification(
    run: dict, observed_checksum: str | None, verdict: str, now: datetime
) -> dict:
    """Apply the checksum rule: a mismatch always yields verdict 'failed'."""
    normalized_verdict = _enum_value(verdict)
    if normalized_verdict not in {"passed", "failed", "inconclusive"}:
        raise ScheduleValidationError(f"invalid verdict '{normalized_verdict}'")
    expected = run.get("checksum_sha256")
    if (
        expected
        and observed_checksum
        and not checksum_matches(expected, observed_checksum)
    ):
        normalized_verdict = "failed"
        reason = "checksum_mismatch"
    else:
        reason = None
    return {
        "verdict": normalized_verdict,
        "checksum_match": checksum_matches(expected, observed_checksum)
        if expected and observed_checksum
        else None,
        "downgraded": reason is not None,
        "reason": reason,
        "evaluated_at": _as_utc(now),
    }


def derive_verification_state(
    *,
    verification_required: bool,
    latest_verification: dict | None,
    now: datetime,
    max_age_minutes: int,
) -> dict:
    if not verification_required:
        return {"state": "not_required", "overdue": False, "data_gaps": []}
    if not latest_verification:
        return {"state": "pending", "overdue": False, "data_gaps": ["verification_missing"]}
    verdict = _enum_value(latest_verification.get("verdict"))
    performed_at = latest_verification.get("performed_at") or latest_verification.get(
        "created_at"
    )
    overdue = False
    data_gaps: list[str] = []
    if performed_at is not None and isinstance(performed_at, datetime):
        age_minutes = (_as_utc(now) - _as_utc(performed_at)).total_seconds() / 60.0
        if age_minutes > max_age_minutes:
            overdue = True
            data_gaps.append("verification_overdue")
    if verdict == "failed":
        state = "failed"
    elif verdict == "inconclusive":
        state = "inconclusive"
    elif verdict == "passed":
        state = "pending" if overdue else "passed"
    else:
        state = "pending"
        data_gaps.append("verification_verdict_unknown")
    return {"state": state, "overdue": overdue, "data_gaps": data_gaps}


def evaluate_retention(
    runs: list[dict], now: datetime, retention_days: int, keep_minimum_count: int
) -> dict:
    """Decide which terminal runs are past retention and may become expired."""
    now_utc = _as_utc(now)
    cutoff = timedelta(days=int(retention_days))
    terminal = [
        run
        for run in runs
        if _enum_value(run.get("status")) in TERMINAL_RUN_STATUSES
        and _enum_value(run.get("status")) != "expired"
    ]

    def run_time(run: dict) -> datetime | None:
        for key in ("completed_at", "started_at", "scheduled_for"):
            value = run.get(key)
            if value is not None:
                return _as_utc(value) if isinstance(value, datetime) else None
        return None

    successful = [
        (time, run)
        for run in terminal
        if _enum_value(run.get("status")) == "succeeded"
        and (time := run_time(run)) is not None
    ]
    successful.sort(key=lambda item: (item[0], str(item[1].get("id"))), reverse=True)
    protected_ids = {
        run.get("id") for _, run in successful[: max(0, int(keep_minimum_count))]
    }
    expired_ids: list = []
    kept_ids: list = []
    for run in terminal:
        run_at = run_time(run)
        run_id = run.get("id")
        if run_id in protected_ids:
            kept_ids.append(run_id)
            continue
        if run_at is not None and run_at + cutoff < now_utc:
            expired_ids.append(run_id)
        else:
            kept_ids.append(run_id)
    return {
        "expired_ids": expired_ids,
        "kept_ids": kept_ids,
        "protected_by_minimum": sorted(protected_ids, key=str),
    }


def backup_coverage(targets: list[dict], policies: list[dict]) -> dict:
    """Fraction of backup targets covered by a non-retired policy."""
    active_policy_ids = {
        policy.get("id") or policy.get("policy_id")
        for policy in policies
        if _enum_value(policy.get("status")) in {"active", "paused"}
    }
    total = len(targets)
    covered = [
        target
        for target in targets
        if (target.get("policy_id") or target.get("backup_policy_id")) in active_policy_ids
    ]
    return {
        "targets_total": total,
        "targets_covered": len(covered),
        "coverage_ratio": round(len(covered) / total, 4) if total else 0.0,
        "uncovered_target_ids": [
            target.get("id")
            for target in targets
            if target not in covered
        ],
    }


def evaluate_policy_compliance(
    *,
    policy: dict,
    runs: list[dict],
    latest_verification: dict | None,
    now: datetime,
) -> dict:
    now_utc = _as_utc(now)
    rpo = evaluate_rpo(runs, int(policy.get("rpo_minutes") or 0), now_utc)
    verification = derive_verification_state(
        verification_required=bool(policy.get("verification_required", True)),
        latest_verification=latest_verification,
        now=now_utc,
        max_age_minutes=int(policy.get("verification_max_age_minutes") or 0),
    )
    recorded_slots = [
        slot for slot in (_run_scheduled_for(run) for run in runs) if slot
    ]
    # Slots before the first recorded run cannot be called missed: the policy
    # history starts with its first observed run.
    lookback: dict = {}
    if recorded_slots:
        lookback["lookback_days"] = max(
            1, int((now_utc - min(recorded_slots)).total_seconds() // 86400)
        )
    missed = missed_slots(
        policy["schedule_cron"],
        policy.get("schedule_timezone") or "UTC",
        int(policy.get("grace_minutes", DEFAULT_GRACE_MINUTES)),
        now_utc,
        runs,
        **lookback,
    )
    retention = evaluate_retention(
        runs,
        now_utc,
        int(policy.get("retention_days") or 0),
        int(policy.get("keep_minimum_count") or 0),
    )
    compliant = rpo["compliant"] and verification["state"] in {"passed", "not_required"} and not missed
    return {
        "compliant": compliant,
        "rpo": rpo,
        "verification": verification,
        "missed_slots": missed,
        "retention": retention,
        "data_gaps": sorted(
            set(rpo["data_gaps"]) | set(verification["data_gaps"])
        ),
    }
