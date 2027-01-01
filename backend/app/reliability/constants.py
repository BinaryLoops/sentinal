"""Frozen constants for Milestone 16 reliability and resilience.

Values come from docs/milestone-16-design.md, docs/milestone-16-data-model.md and
docs/milestone-16-phase2-technical-specification.md. Changing a value that is
persisted with a row (weights, versions) requires a new method version.
"""

from __future__ import annotations

SCORE_METHOD_VERSION = "resilience-v1"
ANALYSIS_ENGINE_VERSION = "analysis-v1"
INSIGHT_TEMPLATE_VERSION = "insight-v1"

OBJECTIVE_STALE_HOURS = 168

# resilience-v1 weights (integers, sum to 100).
SCORE_WEIGHTS: dict[str, int] = {
    "availability": 20,
    "redundancy": 20,
    "backup_coverage": 20,
    "recovery_readiness": 15,
    "dependency_resilience": 10,
    "runtime_resilience_controls": 10,
    "observability": 5,
}

# (grade, minimum overall score), highest first. F is everything below D.
SCORE_GRADE_BANDS: tuple[tuple[str, int], ...] = (
    ("A", 85),
    ("B", 70),
    ("C", 55),
    ("D", 40),
)
SCORE_GRADE_FALLBACK = "F"
SCORE_MIN = 0
SCORE_MAX = 100

# Missing input weight strictly above this makes confidence "low".
LOW_CONFIDENCE_MISSING_WEIGHT = 30
SCORE_CONFIDENCE_VALUES = ("normal", "low")

# Findings deducted from a 20-point redundancy subscore, floored at 0.
REDUNDANCY_SEVERITY_DEDUCTIONS: dict[str, int] = {
    "critical": 20,
    "high": 10,
    "medium": 4,
    "low": 1,
}
# Findings deducted from the 10-point runtime resilience controls subscore.
RUNTIME_CONTROL_SEVERITY_DEDUCTIONS: dict[str, int] = {
    "critical": 10,
    "high": 6,
    "medium": 3,
    "low": 1,
}

# Backup coverage: 50% coverage, 30% success ratio in the last 30 days, 20% verified.
BACKUP_COVERAGE_SUCCESS_WINDOW_DAYS = 30
BACKUP_COVERAGE_SHARES: dict[str, float] = {
    "coverage": 0.5,
    "success_ratio": 0.3,
    "verified": 0.2,
}

# Recovery readiness: 5 + 7 + 3 = 15 points.
RECOVERY_READINESS_POINTS: dict[str, int] = {
    "approved_plan": 5,
    "drill_met_objective": 7,
    "restore_validation_passed": 3,
}

# Observability: 2 + 2 + 1 = 5 points.
OBSERVABILITY_POINTS: dict[str, int] = {
    "monitoring_enabled": 2,
    "telemetry_healthy": 2,
    "profile_present": 1,
}

# At most one on-demand/recomputed snapshot per service per hour unless forced.
SCORE_SNAPSHOT_MIN_INTERVAL_HOURS = 1

# Fixed finding severity mapping (design section D, "Severity mapping").
SEVERITY_MAPPING: dict[str, dict[str, str]] = {
    "single_point_of_failure": {"critical": "critical", "high": "high"},
    "unreplicated_data_store": {"critical": "critical"},
    "shared_dependency": {"critical": "high"},
    "failure_domain_concentration": {"critical": "high"},
    "dependency_cycle": {"critical": "medium"},
    "evidence_gap": {"default": "low"},
}

# Graph and payload limits.
MAX_GRAPH_NODES = 2000
MAX_GRAPH_EDGES = 10000
MAX_CASCADE_DEPTH = 8
MAX_EVIDENCE_BYTES = 64 * 1024
MAX_EVENT_DATA_BYTES = 16 * 1024
MAX_DETAILS_BYTES = 64 * 1024
MAX_IDEMPOTENCY_KEY_LENGTH = 160
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50
INSIGHT_TIMEOUT_SECONDS = 20
MAX_NAME_LENGTH = 120

# Scheduling and staleness defaults.
DEFAULT_GRACE_MINUTES = 30
MAX_GRACE_MINUTES = 1440
DEFAULT_DRILL_CADENCE_DAYS = 90
DEFAULT_PLAN_REVIEW_DAYS = 180
DEFAULT_OBJECTIVE_REVIEW_DAYS = 90

# Retention windows (days).
RETENTION_ANALYSIS_DAYS = 180
RETENTION_SCORE_SNAPSHOT_DAYS = 180
RETENTION_CLOSED_FINDING_DAYS = 730
RETENTION_BACKUP_RUN_DAYS = 730
RETENTION_INSIGHT_DAYS = 365
