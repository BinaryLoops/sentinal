"""Capacity planning over the digital twin.

Reuses historical telemetry and the predictive ``capacity_forecast`` implementation where
telemetry exists; falls back to the modelled baseline utilisation on twin resources.
All output is advisory and estimate-only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitoring import TelemetrySample
from app.models.twin import TwinResource
from app.predictive.baseline import build_behavior_profile
from app.predictive.engine import CAPACITY_SPECS
from app.predictive.forecast import capacity_forecast
from app.twin.topology import TwinGraph, build_twin_graph, resource_node_id, service_node_id

THRESHOLD_BY_METRIC = {
    "cpu_usage_percent": 90.0,
    "memory_usage_percent": 95.0,
    "disk_usage_percent": 95.0,
}

ASSUMPTIONS: tuple[str, ...] = (
    "Utilisation is expressed as percent of capacity (0-100).",
    "Where historical telemetry exists, forecasts reuse the predictive capacity model "
    "(linear/robust trend with confidence bands).",
    "Without telemetry, the modelled baseline utilisation is projected linearly with the "
    "requested growth rate.",
    "Growth is compounded linearly: projected = current x (1 + growth_percent / 100).",
    "Bottleneck thresholds: watch >= 80%, bottleneck >= 90%, critical >= 95%; "
    "exhaustion ETA uses the metric threshold (CPU 90%, memory/disk 95%).",
    "Capacity estimates are advisory and never trigger scaling or remediation.",
)


def _slope_per_day(points: list[tuple[datetime, float]]) -> float:
    if len(points) < 2:
        return 0.0
    t0 = points[0][0]
    xs = [(at - t0).total_seconds() / 86400.0 for at, _ in points]
    ys = [v for _, v in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom <= 0:
        return 0.0
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom


def _status_for(projected: float, threshold: float) -> str:
    if projected >= min(95.0, threshold + 5.0) or projected >= 95.0:
        return "critical"
    if projected >= max(90.0, threshold - 5.0) and projected >= 90.0:
        return "bottleneck"
    if projected >= 80.0:
        return "watch"
    return "healthy"


def _projected_utilization(
    current: float,
    slope_per_day: float,
    growth_percent: float,
    horizon_days: int,
    additional_load: float,
) -> float:
    grown = current * (1.0 + growth_percent / 100.0) + slope_per_day * horizon_days + additional_load
    return round(max(0.0, min(150.0, grown)), 2)


def _resource_entry(
    resource: TwinResource,
    *,
    service_name: str | None,
    growth_percent: float,
    horizon_days: int,
    additional_load: float = 0.0,
) -> dict:
    current = resource.current_utilization
    if current is None:
        current = resource.baseline_utilization
    projected = _projected_utilization(
        float(current), 0.0, growth_percent, horizon_days, additional_load
    )
    threshold = 90.0 if str(resource.kind).endswith("cpu") else 95.0
    headroom = round(max(0.0, 100.0 - projected), 2)
    eta_days = None
    if projected >= threshold and projected > current:
        rate = (projected - current) / max(horizon_days, 1)
        if rate > 0:
            eta_days = round(max(0.0, (threshold - current) / rate * horizon_days), 1) if current < threshold else 0.0
    return {
        "node_id": resource_node_id(resource.id),
        "resource_id": str(resource.id),
        "name": resource.name,
        "kind": resource.kind.value if hasattr(resource.kind, "value") else str(resource.kind),
        "service": service_name,
        "failure_domain": resource.failure_domain,
        "metric": "utilisation_percent",
        "source": "modelled" if resource.is_simulated or resource.current_utilization is None else "twin",
        "current_utilization": round(float(current), 2),
        "projected_utilization": projected,
        "headroom_percent": headroom,
        "threshold": threshold,
        "status": _status_for(projected, threshold),
        "eta_days": eta_days,
        "confidence": 0.5 if resource.current_utilization is None else 0.65,
        "simulated": resource.is_simulated,
        "advisory": True,
    }


def _telemetry_entries(
    db: Session,
    graph: TwinGraph,
    *,
    growth_percent: float,
    horizon_days: int,
    additional_load: dict[str, float],
) -> list[dict]:
    nodes_by_target = {
        node.target_id: node for node in graph.nodes.values() if node.target_id is not None
    }
    if not nodes_by_target:
        return []
    entries: list[dict] = []
    target_ids = list(nodes_by_target.keys())
    for spec in CAPACITY_SPECS:
        rows = db.execute(
            select(
                TelemetrySample.target_id,
                TelemetrySample.collected_at,
                TelemetrySample.value,
            )
            .where(
                TelemetrySample.target_id.in_(target_ids),
                TelemetrySample.metric == spec.metric,
                TelemetrySample.collected_at >= _lookback_start(horizon_days),
            )
            .order_by(TelemetrySample.collected_at.asc())
        ).all()
        grouped: dict[uuid.UUID, list[tuple[datetime, float]]] = {}
        for target_id, collected_at, value in rows:
            grouped.setdefault(target_id, []).append((collected_at, float(value)))
        for target_id, points in grouped.items():
            if len(points) < 8:
                continue
            node = nodes_by_target[target_id]
            profile = build_behavior_profile(points)
            fc = capacity_forecast(spec, points, profile=profile, horizon_hours=horizon_days * 24)
            latest = fc.get("latest_value")
            if latest is None:
                continue
            slope = _slope_per_day(points)
            extra = additional_load.get(spec.metric, 0.0)
            projected = _projected_utilization(
                float(latest), slope, growth_percent, horizon_days, extra
            )
            threshold = float(fc.get("threshold") or THRESHOLD_BY_METRIC.get(spec.metric, 95.0))
            eta_minutes = fc.get("eta_minutes")
            eta_days = round(eta_minutes / 1440.0, 1) if eta_minutes is not None else None
            if projected >= threshold and eta_days is None:
                span = max((points[-1][0] - points[0][0]).total_seconds() / 86400.0, 0.01)
                rate = (float(latest) - points[0][1]) / span
                effective_rate = rate * (1.0 + growth_percent / 100.0)
                if effective_rate > 0 and latest < threshold:
                    eta_days = round((threshold - float(latest)) / effective_rate, 1)
                elif latest >= threshold:
                    eta_days = 0.0
            entries.append(
                {
                    "node_id": node.id,
                    "resource_id": str(node.ref_id) if node.node_type == "resource" else None,
                    "service_id": str(node.service_id) if node.service_id else (str(node.ref_id) if node.node_type == "service" else None),
                    "name": node.name,
                    "kind": node.kind,
                    "metric": spec.metric,
                    "label": spec.label,
                    "source": "telemetry",
                    "current_utilization": round(float(latest), 2),
                    "projected_utilization": projected,
                    "headroom_percent": round(max(0.0, 100.0 - projected), 2),
                    "threshold": round(threshold, 2),
                    "status": _status_for(projected, threshold),
                    "eta_days": eta_days,
                    "eta_minutes": eta_minutes,
                    "confidence": round(float(fc.get("confidence") or 0.0), 3),
                    "trend_per_day": round(slope, 3),
                    "sample_count": len(points),
                    "simulated": False,
                    "advisory": True,
                }
            )
    return entries


def _lookback_start(horizon_days: int) -> datetime:
    from datetime import timedelta

    return datetime.now(UTC) - timedelta(days=max(horizon_days, 7))


def assess_capacity(
    db: Session,
    graph: TwinGraph | None = None,
    *,
    growth_percent: float = 0.0,
    horizon_days: int = 30,
    additional_load: dict[str, float] | None = None,
    target_service_id: uuid.UUID | None = None,
) -> dict:
    graph = graph or build_twin_graph(db)
    additional = dict(additional_load or {})
    telemetry_entries = _telemetry_entries(
        db,
        graph,
        growth_percent=growth_percent,
        horizon_days=horizon_days,
        additional_load=additional,
    )

    service_names = {str(n.ref_id): n.name for n in graph.service_nodes()}
    resources = list(db.scalars(select(TwinResource).order_by(TwinResource.name)))
    resource_entries: list[dict] = []
    for res in resources:
        if target_service_id is not None and res.service_id != target_service_id:
            continue
        extra = 0.0
        if additional:
            extra = float(additional.get("cpu_usage_percent", additional.get("utilisation_percent", 0.0)))
        entry = _resource_entry(
            res,
            service_name=service_names.get(str(res.service_id)) if res.service_id else None,
            growth_percent=growth_percent,
            horizon_days=horizon_days,
            additional_load=extra,
        )
        resource_entries.append(entry)

    if target_service_id is not None:
        telemetry_entries = [
            e
            for e in telemetry_entries
            if e.get("service_id") == str(target_service_id)
            or e["node_id"] == service_node_id(target_service_id)
        ]
        resource_entries = [e for e in resource_entries if e.get("service") == service_names.get(str(target_service_id))]

    entries = telemetry_entries + [
        e for e in resource_entries if not e.get("simulated", False)
    ]
    simulated_entries = [e for e in resource_entries if e.get("simulated", False)]
    bottlenecks = sorted(
        [e for e in entries if e["status"] in ("critical", "bottleneck", "watch")],
        key=lambda e: (
            0 if e["status"] == "critical" else 1 if e["status"] == "bottleneck" else 2,
            e["headroom_percent"],
            e["name"],
        ),
    )
    recommendations = _recommendations(bottlenecks, graph)
    status_counts = {"healthy": 0, "watch": 0, "bottleneck": 0, "critical": 0}
    for entry in entries:
        status_counts[entry["status"]] = status_counts.get(entry["status"], 0) + 1
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "horizon_days": horizon_days,
        "growth_percent": growth_percent,
        "additional_load": additional,
        "entries": sorted(entries, key=lambda e: (-_status_rank(e["status"]), e["headroom_percent"], e["name"])),
        "simulated_entries": simulated_entries,
        "bottlenecks": bottlenecks[:20],
        "status_counts": status_counts,
        "recommendations": recommendations,
        "summary": {
            "assessed": len(entries),
            "healthy": status_counts["healthy"],
            "watch": status_counts["watch"],
            "bottleneck": status_counts["bottleneck"],
            "critical": status_counts["critical"],
            "telemetry_backed": sum(1 for e in entries if e["source"] == "telemetry"),
            "lowest_headroom_percent": min((e["headroom_percent"] for e in entries), default=None),
        },
        "advisory": True,
        "simulated": False,
        "assumptions": list(ASSUMPTIONS),
    }


def _status_rank(status: str) -> int:
    return {"critical": 0, "bottleneck": 1, "watch": 2, "healthy": 3}.get(status, 4)


def _recommendations(bottlenecks: list[dict], graph: TwinGraph) -> list[str]:
    recs: list[str] = []
    seen: set[str] = set()
    for item in bottlenecks:
        name = item["name"]
        if name in seen:
            continue
        seen.add(name)
        if item["status"] == "critical":
            recs.append(
                f"Add capacity or replicas to {name}: projected {item['projected_utilization']}% against a "
                f"{item['threshold']}% threshold ({item['headroom_percent']}% headroom)."
            )
        elif item["status"] == "bottleneck":
            eta = f", exhaustion in ~{item['eta_days']} days" if item.get("eta_days") is not None else ""
            recs.append(
                f"Plan a scale-up for {name}: projected {item['projected_utilization']}%{eta}."
            )
        else:
            recs.append(f"Monitor {name}: projected utilisation {item['projected_utilization']}%.")
    return recs[:12]
