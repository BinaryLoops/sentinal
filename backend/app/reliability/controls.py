"""Runtime resilience control assessment and recommendations.

Pure functions. ``recommendation_applied`` is never an input to ``assess``; it
is only exposed as an attestation level in the returned assessment.
"""

from __future__ import annotations

CONTROL_TYPES: tuple[str, ...] = (
    "timeout",
    "retry_policy",
    "exponential_backoff_jitter",
    "circuit_breaker",
    "bulkhead_isolation",
    "rate_limit",
    "load_shedding",
    "graceful_degradation",
    "failover_coordination",
)

CONTROL_TEMPLATES: dict[str, dict] = {
    "timeout": {
        "label": "Request timeout",
        "measured_field": "timeout_ms",
        "recommended_config": {"timeout_ms": 2000, "p99_dependency_ms": 800},
        "guidance": "Set an explicit request timeout below the caller deadline.",
    },
    "retry_policy": {
        "label": "Retry policy",
        "measured_field": "max_retries",
        "recommended_config": {"max_retries": 3, "retry_on": ["timeout", "503"]},
        "guidance": "Bound retries and retry only idempotent or safe operations.",
    },
    "exponential_backoff_jitter": {
        "label": "Exponential backoff with jitter",
        "measured_field": "base_delay_ms",
        "recommended_config": {
            "base_delay_ms": 200,
            "factor": 2,
            "max_delay_ms": 5000,
            "jitter": True,
        },
        "guidance": "Use exponential backoff with jitter to avoid retry storms.",
    },
    "circuit_breaker": {
        "label": "Circuit breaker",
        "measured_field": "failure_rate_threshold",
        "recommended_config": {
            "failure_rate_threshold": 0.5,
            "min_requests": 20,
            "open_seconds": 30,
            "half_open_probes": 3,
        },
        "guidance": "Open the circuit on sustained failure and probe half-open slowly.",
    },
    "bulkhead_isolation": {
        "label": "Bulkhead isolation",
        "measured_field": "max_concurrency",
        "recommended_config": {"max_concurrency": 50, "queue_size": 100},
        "guidance": "Isolate the dependency behind its own connection or worker pool.",
    },
    "rate_limit": {
        "label": "Rate limit",
        "measured_field": "requests_per_second",
        "recommended_config": {"requests_per_second": 100, "burst": 200},
        "guidance": "Enforce a per-client and per-dependency rate limit.",
    },
    "load_shedding": {
        "label": "Load shedding",
        "measured_field": "shed_threshold_ratio",
        "recommended_config": {"shed_threshold_ratio": 0.85, "shed_priority": "low"},
        "guidance": "Shed low-priority load before saturation causes a full outage.",
    },
    "graceful_degradation": {
        "label": "Graceful degradation",
        "measured_field": "degraded_mode",
        "recommended_config": {"degraded_mode": "cached_read_only"},
        "guidance": "Define a degraded path that serves cached or partial results.",
    },
    "failover_coordination": {
        "label": "Failover coordination",
        "measured_field": "failover_owner",
        "recommended_config": {"failover_owner": "platform-oncall", "runbook": True},
        "guidance": "Name the failover owner and link the failover runbook.",
    },
}

TIER_EXPECTED_CONTROLS: dict[str, tuple[str, ...]] = {
    "critical": CONTROL_TYPES,
    "high": (
        "timeout",
        "retry_policy",
        "exponential_backoff_jitter",
        "circuit_breaker",
        "rate_limit",
        "graceful_degradation",
        "failover_coordination",
    ),
    "medium": (
        "timeout",
        "retry_policy",
        "exponential_backoff_jitter",
        "rate_limit",
        "graceful_degradation",
    ),
    "standard": ("timeout", "retry_policy", "graceful_degradation"),
    "low": ("timeout",),
}


class ControlValidationError(ValueError):
    code = "invalid_control_type"


def _enum_value(value):
    return value.value if hasattr(value, "value") else value


def expectation_template(control_type: str) -> dict:
    normalized = _enum_value(control_type)
    if normalized not in CONTROL_TEMPLATES:
        raise ControlValidationError(
            f"invalid_control_type: unknown control type '{normalized}'"
        )
    template = CONTROL_TEMPLATES[normalized]
    field = template["measured_field"]
    return {
        "measured_field": field,
        "required_fields": [field],
        "recommended_config": dict(template["recommended_config"]),
        "min": 0,
    }


def expected_control_types(tier: str | None) -> list[str]:
    return list(TIER_EXPECTED_CONTROLS.get(str(tier or "standard").lower(), TIER_EXPECTED_CONTROLS["standard"]))


def _check_expectation(expectation: dict | None, observed: dict | None) -> tuple[bool, list[str]]:
    failures: list[str] = []
    if not observed or not isinstance(observed, dict):
        return False, ["observed_value_missing"]
    for field_name, rule in (expectation or {}).items():
        if field_name in {"required_fields", "recommended_config"}:
            continue
        if not isinstance(rule, dict):
            continue
        if rule.get("required") and (observed.get(field_name) is None):
            failures.append(f"{field_name}_missing")
            continue
        value = observed.get(field_name)
        if value is None:
            continue
        if "equals" in rule and value != rule["equals"]:
            failures.append(f"{field_name}_not_equal")
        if "min" in rule and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < rule["min"]:
                failures.append(f"{field_name}_below_min")
        if "max" in rule and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value > rule["max"]:
                failures.append(f"{field_name}_above_max")
        if "in" in rule and value not in rule["in"]:
            failures.append(f"{field_name}_not_allowed")
    for required in (expectation or {}).get("required_fields", []):
        if observed.get(required) in (None, ""):
            failures.append(f"{required}_missing")
    return not failures, failures


def assess(control_row: dict) -> dict:
    """Assess one control row: not_applicable, unknown, compliant or gap."""
    control_type = _enum_value(control_row.get("control_type"))
    if control_type not in CONTROL_TEMPLATES:
        raise ControlValidationError(
            f"invalid_control_type: unknown control type '{control_type}'"
        )
    instance_id = control_row.get("id")
    attestation = {
        "recommendation_applied": bool(control_row.get("recommendation_applied", False)),
        "attestation_level": "attested"
        if control_row.get("recommendation_applied")
        else "self_reported",
    }
    if control_row.get("not_applicable"):
        return {
            "control_type": control_type,
            "instance_id": instance_id,
            "status": "not_applicable",
            "failures": [],
            "observation_source": control_row.get("observation_source"),
            **attestation,
        }
    source = _enum_value(control_row.get("observation_source"))
    observed = control_row.get("observed_value")
    if source in (None, "", "unknown") or observed is None:
        return {
            "control_type": control_type,
            "instance_id": instance_id,
            "status": "unknown",
            "failures": ["observation_unknown"],
            "observation_source": source or "unknown",
            **attestation,
        }
    expectation = control_row.get("expectation")
    if expectation is None:
        expectation = expectation_template(control_type)
    passed, failures = _check_expectation(expectation, observed)
    return {
        "control_type": control_type,
        "instance_id": instance_id,
        "status": "compliant" if passed else "gap",
        "failures": failures,
        "observation_source": source,
        **attestation,
    }


def recommend(control_row: dict) -> dict | None:
    """Return text and recommended_config for a gap or unknown control; None otherwise."""
    assessment = assess(control_row)
    if assessment["status"] not in {"gap", "unknown"}:
        return None
    control_type = assessment["control_type"]
    template = CONTROL_TEMPLATES[control_type]
    failures = ", ".join(assessment["failures"]) or "expectation not met"
    return {
        "control_type": control_type,
        "instance_id": assessment["instance_id"],
        "text": (
            f"{template['label']} for {control_row.get('service_name') or control_row.get('service_id') or 'service'} "
            f"needs attention ({failures}). {template['guidance']}"
        ),
        "recommended_config": dict(template["recommended_config"]),
    }


def count_controls_at_ceiling(controls: list[dict], ceiling: int = 5) -> int:
    return min(len(controls), int(ceiling))


def evaluate_service_controls(
    *,
    service_id: str,
    service_name: str | None,
    tier: str | None,
    controls: list[dict],
    ceiling: int = 5,
) -> dict:
    """Assess recorded controls against the tier expectation and emit findings."""
    expected = expected_control_types(tier)
    by_type: dict[str, list[dict]] = {}
    for row in controls:
        control_type = _enum_value(row.get("control_type"))
        if control_type not in CONTROL_TEMPLATES:
            raise ControlValidationError(
                f"invalid_control_type: unknown control type '{control_type}'"
            )
        by_type.setdefault(control_type, []).append(row)

    assessments: list[dict] = []
    findings: list[dict] = []
    recommendations: list[dict] = []
    for control_type in expected:
        rows = by_type.get(control_type) or []
        if not rows:
            assessments.append(
                {
                    "control_type": control_type,
                    "instance_id": None,
                    "status": "gap",
                    "failures": ["control_not_recorded"],
                    "observation_source": None,
                    "recommendation_applied": False,
                    "attestation_level": "self_reported",
                }
            )
            row = {
                "control_type": control_type,
                "service_id": service_id,
                "service_name": service_name,
                "observation_source": "unknown",
                "observed_value": None,
            }
            recommendation = recommend(row)
            recommendations.append(recommendation)
            findings.append(
                _control_finding(
                    finding_type="resilience_control_gap",
                    service_id=service_id,
                    service_name=service_name,
                    tier=tier,
                    control_type=control_type,
                    failures=["control_not_recorded"],
                )
            )
            continue
        for row in rows:
            assessment = assess(row)
            assessments.append(assessment)
            if assessment["status"] == "gap":
                recommendation = recommend(row)
                if recommendation:
                    recommendations.append(recommendation)
                findings.append(
                    _control_finding(
                        finding_type="resilience_control_gap",
                        service_id=service_id,
                        service_name=service_name,
                        tier=tier,
                        control_type=control_type,
                        failures=assessment["failures"],
                    )
                )
            elif assessment["status"] == "unknown":
                recommendation = recommend(row)
                if recommendation:
                    recommendations.append(recommendation)
                findings.append(
                    _control_finding(
                        finding_type="resilience_control_unknown",
                        service_id=service_id,
                        service_name=service_name,
                        tier=tier,
                        control_type=control_type,
                        failures=assessment["failures"],
                    )
                )
    recommended = recommendations[: max(0, int(ceiling))]
    summary = {
        "expected": len(expected),
        "compliant": sum(1 for a in assessments if a["status"] == "compliant"),
        "gap": sum(1 for a in assessments if a["status"] == "gap"),
        "unknown": sum(1 for a in assessments if a["status"] == "unknown"),
        "not_applicable": sum(1 for a in assessments if a["status"] == "not_applicable"),
    }
    return {
        "service_id": service_id,
        "tier": str(tier or "standard").lower(),
        "assessments": assessments,
        "summary": summary,
        "findings": findings,
        "recommendations": recommended,
        "recommended_count": len(recommended),
    }


def _control_finding(
    *,
    finding_type: str,
    service_id: str,
    service_name: str | None,
    tier: str | None,
    control_type: str,
    failures: list[str],
) -> dict:
    from app.reliability.dependency_analysis import fingerprint

    critical_tier = str(tier or "").lower() == "critical"
    if finding_type == "resilience_control_gap":
        severity = "high" if critical_tier else "medium"
    else:
        severity = "low"
    return {
        "finding_type": finding_type,
        "category": "runtime_resilience",
        "severity": severity,
        "target_type": "service",
        "target_ref": service_id,
        "title": f"{CONTROL_TEMPLATES[control_type]['label']}: {finding_type.replace('_', ' ')}",
        "summary": (
            f"{service_name or service_id} {finding_type.replace('_', ' ')} for "
            f"{CONTROL_TEMPLATES[control_type]['label']} ({', '.join(failures)})."
        ),
        "evidence": {
            "service_id": service_id,
            "service_name": service_name,
            "control_type": control_type,
            "failures": failures,
        },
        "data_gaps": [],
        "fingerprint": fingerprint(finding_type, "service_control", f"{service_id}|{control_type}"),
    }


def _count(value) -> int:
    if isinstance(value, (list, tuple, set)):
        return len(value)
    return int(value or 0)


def check_blast_radius(scope: dict, limit: dict) -> dict:
    """Fail when affected nodes or critical services exceed the configured limit."""
    nodes = _count(
        scope.get("affected_node_ids")
        if "affected_node_ids" in scope
        else scope.get("nodes", scope.get("affected_nodes", 0))
    )
    critical_services = _count(
        scope.get("critical_services")
        if "critical_services" in scope
        else scope.get("critical_service_count", 0)
    )
    max_nodes = limit.get("max_nodes") if isinstance(limit, dict) else None
    max_critical = (
        limit.get("max_critical_services") if isinstance(limit, dict) else None
    )
    exceeded = False
    reasons: list[str] = []
    if max_nodes is not None and nodes > int(max_nodes):
        exceeded = True
        reasons.append("max_nodes")
    if max_critical is not None and critical_services > int(max_critical):
        exceeded = True
        reasons.append("max_critical_services")
    return {
        "allowed": not exceeded,
        "code": "blast_radius_exceeded" if exceeded else None,
        "reasons": reasons,
        "nodes": nodes,
        "critical_services": critical_services,
        "limit": {
            "max_nodes": max_nodes,
            "max_critical_services": max_critical,
        },
    }
