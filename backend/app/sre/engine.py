"""Pure, deterministic error-budget and burn-rate calculations.

The engine has no database or clock access: every function takes explicit inputs so the
same inputs always produce the same output. Time is expressed in minutes of the sliding
window and is converted from the raw good/bad event counts using the SLI definition.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.models.enums import DataQualityStatus, ErrorBudgetStatus, MetricComparator

# Multi-window, multi-burn-rate policy following the SRE workbook defaults.
DEFAULT_BURN_POLICY: tuple[dict[str, Any], ...] = (
    {
        "rule": "fast_burn",
        "threshold": 14.4,
        "short_window_seconds": 300,
        "long_window_seconds": 3600,
        "severity": "critical",
        "page": True,
        "description": "2% of budget in 1 hour (14.4x burn) — page immediately",
    },
    {
        "rule": "slow_burn",
        "threshold": 6.0,
        "short_window_seconds": 1800,
        "long_window_seconds": 21600,
        "severity": "high",
        "page": False,
        "description": "5% of budget in 6 hours (6x burn) — page on-call",
    },
    {
        "rule": "ticket_burn",
        "threshold": 1.0,
        "short_window_seconds": 21600,
        "long_window_seconds": 259200,
        "severity": "low",
        "page": False,
        "description": "10% of budget in 3 days (1x burn) — open a ticket",
    },
)

WARNING_REMAINING_PERCENT = 25.0
CRITICAL_REMAINING_PERCENT = 10.0
VALID_RULES = {"fast_burn", "slow_burn", "ticket_burn"}
VALID_SEVERITIES = {"critical", "high", "medium", "low"}
INSUFFICIENT_DATA_QUALITY = {
    DataQualityStatus.missing,
    DataQualityStatus.invalid,
    DataQualityStatus.stale,
}

_COMPARATORS = {
    MetricComparator.gte: lambda value, threshold: value >= threshold,
    MetricComparator.gt: lambda value, threshold: value > threshold,
    MetricComparator.lte: lambda value, threshold: value <= threshold,
    MetricComparator.lt: lambda value, threshold: value < threshold,
    MetricComparator.eq: lambda value, threshold: math.isclose(value, threshold, rel_tol=1e-9, abs_tol=1e-9),
}


@dataclass(frozen=True)
class Counts:
    good: int = 0
    bad: int = 0
    excluded: int = 0

    @property
    def total(self) -> int:
        return self.good + self.bad


@dataclass(frozen=True)
class BudgetComputation:
    total_events: int
    good_events: int
    bad_events: int
    excluded_events: int
    sli_percent: float | None
    allowed_bad_ratio: float
    budget_total_minutes: float
    budget_consumed_minutes: float
    budget_remaining_minutes: float
    budget_remaining_percent: float | None
    burn_rate: float | None
    burn_classification: str
    time_to_exhaustion_minutes: float | None
    status: ErrorBudgetStatus
    data_quality_status: DataQualityStatus
    data_quality: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_events": self.total_events,
            "good_events": self.good_events,
            "bad_events": self.bad_events,
            "excluded_events": self.excluded_events,
            "sli_percent": self.sli_percent,
            "allowed_bad_ratio": self.allowed_bad_ratio,
            "budget_total_minutes": self.budget_total_minutes,
            "budget_consumed_minutes": self.budget_consumed_minutes,
            "budget_remaining_minutes": self.budget_remaining_minutes,
            "budget_remaining_percent": self.budget_remaining_percent,
            "burn_rate": self.burn_rate,
            "burn_classification": self.burn_classification,
            "time_to_exhaustion_minutes": self.time_to_exhaustion_minutes,
            "status": self.status.value,
            "data_quality_status": self.data_quality_status.value,
            "data_quality": self.data_quality,
        }


def compare_value(value: float, comparator: MetricComparator | str, threshold: float) -> bool:
    """Return True when ``value`` satisfies the comparator against ``threshold``."""
    if isinstance(comparator, str):
        comparator = MetricComparator(comparator)
    fn = _COMPARATORS.get(comparator)
    if fn is None:  # pragma: no cover - enum guards this
        raise ValueError(f"Unsupported comparator: {comparator}")
    return bool(fn(float(value), float(threshold)))


def normalize_policy(raw: Any) -> list[dict[str, Any]]:
    """Validate a burn-rate policy override and merge it with the defaults.

    ``raw`` may be ``None`` (defaults), or a list/dict of rule overrides. Only the runbook
    rules ``fast_burn``, ``slow_burn`` and ``ticket_burn`` are accepted. The returned policy
    always contains all three rules in that order: rules that ``raw`` does not mention keep
    their default values. Window values are not clamped here; they are clamped to the SLO's
    own window at evaluation time (see ``SREService.evaluate_slo``).
    """
    defaults = {item["rule"]: dict(item) for item in DEFAULT_BURN_POLICY}
    if not raw:
        return [dict(defaults[rule]) for rule in ("fast_burn", "slow_burn", "ticket_burn")]

    if isinstance(raw, dict):
        raw = raw.get("rules") or []
    if not isinstance(raw, list):
        raise ValueError("burn_policy must be a list of burn-rate rules")
    overrides: dict[str, dict[str, Any]] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("Each burn_policy rule must be an object")
        rule = str(entry.get("rule", "")).strip()
        if rule not in VALID_RULES:
            raise ValueError(f"Unknown burn-rate rule '{rule}'; expected one of fast_burn, slow_burn, ticket_burn")
        if rule in overrides:
            raise ValueError(f"Duplicate burn-rate rule '{rule}'")
        merged = dict(defaults[rule])
        for key in ("threshold", "short_window_seconds", "long_window_seconds"):
            if key in entry and entry[key] is not None:
                merged[key] = float(entry[key]) if key == "threshold" else int(entry[key])
        if "severity" in entry and entry["severity"] is not None:
            severity = str(entry["severity"]).strip().lower()
            if severity not in VALID_SEVERITIES:
                raise ValueError(f"Invalid severity '{severity}' in burn_policy rule '{rule}'")
            merged["severity"] = severity
        if "page" in entry and entry["page"] is not None:
            merged["page"] = bool(entry["page"])
        if "description" in entry and entry["description"] is not None:
            merged["description"] = str(entry["description"])[:255]
        if merged["threshold"] <= 0:
            raise ValueError(f"Burn-rate threshold must be positive for rule '{rule}'")
        if merged["short_window_seconds"] <= 0 or merged["long_window_seconds"] <= 0:
            raise ValueError(f"Burn-rate windows must be positive for rule '{rule}'")
        if merged["short_window_seconds"] > merged["long_window_seconds"]:
            raise ValueError(f"Short window must not exceed long window for rule '{rule}'")
        overrides[rule] = merged
    if not overrides:
        return normalize_policy(None)
    return [
        dict(overrides[rule]) if rule in overrides else dict(defaults[rule])
        for rule in ("fast_burn", "slow_burn", "ticket_burn")
    ]


def allowed_bad_ratio(target_percent: float) -> float:
    if not 0 < float(target_percent) < 100:
        raise ValueError("target_percent must be between 0 and 100 (exclusive)")
    return 1.0 - float(target_percent) / 100.0


def classify_burn_rate(burn_rate: float | None, policy: list[dict[str, Any]] | None = None) -> str:
    if burn_rate is None:
        return "unknown"
    rules = policy or normalize_policy(None)
    thresholds = {rule["rule"]: float(rule["threshold"]) for rule in rules}
    fast = thresholds.get("fast_burn", 14.4)
    slow = thresholds.get("slow_burn", 6.0)
    ticket = thresholds.get("ticket_burn", 1.0)
    if burn_rate >= fast:
        return "rapid"
    if burn_rate >= slow:
        return "sustained"
    if burn_rate >= ticket:
        return "elevated"
    return "low"


def classify_data_quality(
    *,
    total_rows: int,
    valid_events: int,
    invalid_events: int,
    excluded_events: int,
    latest_age_seconds: float | None,
    expected_events: int,
    stale_after_seconds: float,
) -> tuple[DataQualityStatus, dict[str, Any]]:
    """Classify the quality of the telemetry used for an SLO evaluation.

    ``missing``, ``invalid`` and ``stale`` mean the data cannot support an SLO verdict.
    ``partial`` means enough valid data exists to calculate, but the coverage or
    classification problem is recorded alongside the result.
    """
    details = {
        "rows": total_rows,
        "valid_events": valid_events,
        "invalid_events": invalid_events,
        "excluded_events": excluded_events,
        "expected_events": max(1, expected_events),
        "latest_age_seconds": round(latest_age_seconds, 3) if latest_age_seconds is not None else None,
        "stale_after_seconds": round(stale_after_seconds, 3),
    }
    if total_rows == 0:
        details["reason"] = "no telemetry rows in window"
        return DataQualityStatus.missing, details
    if valid_events == 0:
        details["reason"] = "all telemetry rows were invalid or excluded"
        return DataQualityStatus.invalid, details
    if latest_age_seconds is not None and latest_age_seconds > stale_after_seconds:
        details["reason"] = "latest telemetry row is older than the staleness threshold"
        return DataQualityStatus.stale, details
    if invalid_events > 0 or excluded_events > 0 or total_rows < max(1, expected_events):
        reasons = []
        if invalid_events > 0:
            reasons.append("invalid rows present")
        if excluded_events > 0:
            reasons.append("excluded rows present")
        if total_rows < max(1, expected_events):
            reasons.append("fewer rows than expected")
        details["reason"] = "; ".join(reasons)
        return DataQualityStatus.partial, details
    return DataQualityStatus.ok, details


def compute_budget(
    counts: Counts,
    *,
    target_percent: float,
    window_minutes: float,
    data_quality_status: DataQualityStatus = DataQualityStatus.ok,
    data_quality: dict[str, Any] | None = None,
    burn_policy: list[dict[str, Any]] | None = None,
    warning_remaining_percent: float = WARNING_REMAINING_PERCENT,
    critical_remaining_percent: float = CRITICAL_REMAINING_PERCENT,
) -> BudgetComputation:
    allowed = allowed_bad_ratio(target_percent)
    budget_total_minutes = float(window_minutes) * allowed
    quality = data_quality or {}
    base = dict(
        total_events=counts.total,
        good_events=counts.good,
        bad_events=counts.bad,
        excluded_events=counts.excluded,
        allowed_bad_ratio=allowed,
        budget_total_minutes=round(budget_total_minutes, 4),
        data_quality_status=data_quality_status,
        data_quality=quality,
    )

    if data_quality_status in INSUFFICIENT_DATA_QUALITY:
        return BudgetComputation(
            sli_percent=None,
            budget_consumed_minutes=0.0,
            budget_remaining_minutes=round(budget_total_minutes, 4),
            budget_remaining_percent=None,
            burn_rate=None,
            burn_classification="unknown",
            time_to_exhaustion_minutes=None,
            status=ErrorBudgetStatus.insufficient_data,
            **base,
        )

    if counts.total == 0:
        quality = {**quality, "reason": "no valid events in window"}
        return BudgetComputation(
            sli_percent=None,
            budget_consumed_minutes=0.0,
            budget_remaining_minutes=round(budget_total_minutes, 4),
            budget_remaining_percent=100.0,
            burn_rate=None,
            burn_classification="unknown",
            time_to_exhaustion_minutes=None,
            status=ErrorBudgetStatus.insufficient_data,
            **{**base, "data_quality": quality},
        )

    sli_percent = (counts.good / counts.total) * 100.0
    bad_ratio = counts.bad / counts.total
    burn_rate = bad_ratio / allowed if allowed > 0 else None
    consumed = budget_total_minutes * burn_rate if burn_rate is not None else 0.0
    consumed = max(0.0, consumed)
    remaining_minutes = max(0.0, budget_total_minutes - consumed)
    remaining_percent = (remaining_minutes / budget_total_minutes) * 100.0 if budget_total_minutes > 0 else 0.0
    remaining_percent = max(0.0, min(100.0, remaining_percent))

    if consumed >= budget_total_minutes - 1e-9:
        status = ErrorBudgetStatus.exhausted
        remaining_minutes = 0.0
        remaining_percent = 0.0
    elif remaining_percent <= critical_remaining_percent:
        status = ErrorBudgetStatus.critical
    elif remaining_percent <= warning_remaining_percent:
        status = ErrorBudgetStatus.warning
    else:
        status = ErrorBudgetStatus.healthy

    time_to_exhaustion: float | None = None
    if consumed > 0 and remaining_minutes > 0 and window_minutes > 0:
        consumption_per_minute = consumed / float(window_minutes)
        if consumption_per_minute > 0:
            time_to_exhaustion = round(remaining_minutes / consumption_per_minute, 3)

    return BudgetComputation(
        sli_percent=round(sli_percent, 6),
        budget_consumed_minutes=round(consumed, 4),
        budget_remaining_minutes=round(remaining_minutes, 4),
        budget_remaining_percent=round(remaining_percent, 6),
        burn_rate=round(burn_rate, 6) if burn_rate is not None else None,
        burn_classification=classify_burn_rate(burn_rate, burn_policy),
        time_to_exhaustion_minutes=time_to_exhaustion,
        status=status,
        **{**base, "budget_total_minutes": round(budget_total_minutes, 4)},
    )


def burn_rate_for(counts: Counts, target_percent: float) -> float | None:
    if counts.total == 0:
        return None
    allowed = allowed_bad_ratio(target_percent)
    return (counts.bad / counts.total) / allowed if allowed > 0 else None


def evaluate_burn_rule(
    *,
    short_counts: Counts,
    long_counts: Counts,
    threshold: float,
    target_percent: float,
    data_quality_status: DataQualityStatus = DataQualityStatus.ok,
) -> dict[str, Any]:
    """Evaluate one multi-window burn-rate rule (short AND long must exceed threshold)."""
    if data_quality_status in INSUFFICIENT_DATA_QUALITY:
        return {
            "short_burn_rate": None,
            "long_burn_rate": None,
            "max_burn_rate": None,
            "exceeded": False,
            "pending": False,
            "reason": "insufficient_data",
        }
    short_rate = burn_rate_for(short_counts, target_percent)
    long_rate = burn_rate_for(long_counts, target_percent)
    if short_rate is None or long_rate is None:
        return {
            "short_burn_rate": short_rate,
            "long_burn_rate": long_rate,
            "max_burn_rate": None,
            "exceeded": False,
            "pending": False,
            "reason": "no_traffic",
        }
    short_exceeded = short_rate >= threshold
    long_exceeded = long_rate >= threshold
    return {
        "short_burn_rate": round(short_rate, 6),
        "long_burn_rate": round(long_rate, 6),
        "max_burn_rate": round(max(short_rate, long_rate), 6),
        "exceeded": bool(short_exceeded and long_exceeded),
        "pending": bool(short_exceeded and not long_exceeded),
        "reason": "multi_window_threshold_exceeded"
        if short_exceeded and long_exceeded
        else "short_window_exceeded_only"
        if short_exceeded
        else "below_threshold",
    }
