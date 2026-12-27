"""Alert correlation.

Pairwise scoring is a deterministic, explainable sum of five signals. Time proximity is
never sufficient on its own: a pair can only correlate when at least one structural
signal (topology, shared resource, symptom relationship or history) is present.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import AlertRule, AlertStatus
from app.models.intelligence import ServiceDependency
from app.services.alert_normalize import ensure_aware, utcnow

WEIGHTS = {
    "time_proximity": 0.20,
    "topology": 0.35,
    "shared_resource": 0.20,
    "symptom_relationship": 0.15,
    "history": 0.10,
}

SEVERITY_CONFIDENCE = {"critical": 0.9, "high": 0.75, "medium": 0.55, "low": 0.4}

SYMPTOM_GROUPS: list[set[str]] = [
    {AlertRule.host_down.value, AlertRule.target_down.value, AlertRule.service_down.value, AlertRule.missing_telemetry.value},
    {
        AlertRule.high_cpu.value,
        AlertRule.high_memory.value,
        AlertRule.high_disk.value,
        AlertRule.anomaly.value,
        AlertRule.forecast.value,
        AlertRule.service_degraded.value,
        AlertRule.service_down.value,
    },
    {AlertRule.service_down.value, AlertRule.service_degraded.value},
]


@dataclass
class AlertNode:
    id: str
    title: str
    rule: str
    severity: str
    service_id: str | None
    target_id: str | None
    instance: str | None
    job: str | None
    metric: str | None
    first_seen: datetime
    last_seen: datetime
    service_name: str | None = None

    @property
    def covered_at(self) -> datetime:
        return max(self.last_seen, self.first_seen)


@dataclass
class CorrelationFactor:
    name: str
    score: float
    weight: float
    detail: str

    @property
    def contribution(self) -> float:
        return round(self.score * self.weight, 4)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "score": round(self.score, 3),
            "weight": self.weight,
            "contribution": self.contribution,
            "detail": self.detail,
        }


@dataclass
class CorrelationResult:
    score: float
    confidence: float
    structural: bool
    eligible: bool
    factors: list[CorrelationFactor] = field(default_factory=list)
    summary: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 3),
            "confidence": round(self.confidence, 3),
            "eligible": self.eligible,
            "structural": self.structural,
            "summary": self.summary,
            "factors": [factor.as_dict() for factor in self.factors],
        }


@dataclass
class CorrelationGroup:
    alerts: list[AlertNode]
    confidence: float
    score: float
    summary: str
    edges: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "alert_ids": [node.id for node in self.alerts],
            "confidence": round(self.confidence, 3),
            "score": round(self.score, 3),
            "summary": self.summary,
            "edges": self.edges,
            "members": [
                {
                    "alert_id": node.id,
                    "title": node.title,
                    "rule": node.rule,
                    "severity": node.severity,
                    "service_id": node.service_id,
                    "service_name": node.service_name,
                    "target_id": node.target_id,
                    "instance": node.instance,
                    "metric": node.metric,
                    "first_seen_at": node.first_seen.isoformat(),
                    "last_seen_at": node.last_seen.isoformat(),
                }
                for node in self.alerts
            ],
        }


@dataclass
class Topology:
    # service_id -> set of services it depends on (upstream)
    depends_on: dict[str, set[str]] = field(default_factory=dict)
    service_names: dict[str, str] = field(default_factory=dict)

    def add_edge(self, service_id: str, depends_on: str, service_name: str | None = None) -> None:
        self.depends_on.setdefault(service_id, set()).add(depends_on)
        if service_name:
            self.service_names[service_id] = service_name

    def related(self, left: str | None, right: str | None) -> tuple[float, str] | None:
        if not left or not right:
            return None
        if left == right:
            name = self.service_names.get(left) or "the same service"
            return 0.9, f"Both alerts affect {name}"
        if right in self.depends_on.get(left, set()):
            name_left = self.service_names.get(left, "one service")
            name_right = self.service_names.get(right, "the other service")
            return 0.85, f"{name_left} depends on {name_right}, which is alerting"
        if left in self.depends_on.get(right, set()):
            name_left = self.service_names.get(left, "one service")
            name_right = self.service_names.get(right, "the other service")
            return 0.85, f"{name_right} depends on {name_left}, which is alerting"
        return None


def node_from_alert(alert: Alert) -> AlertNode:
    labels = {}
    if isinstance(alert.evidence, dict):
        labels = alert.evidence.get("labels", {}) or {}
    return AlertNode(
        id=str(alert.id),
        title=alert.title,
        rule=alert.rule.value if hasattr(alert.rule, "value") else str(alert.rule),
        severity=alert.severity.value if hasattr(alert.severity, "value") else str(alert.severity),
        service_id=str(alert.service_id) if alert.service_id else None,
        target_id=str(alert.target_id) if alert.target_id else None,
        instance=labels.get("instance") or labels.get("host"),
        job=labels.get("job"),
        metric=(
            labels.get("metric") or (alert.evidence or {}).get("metric")
            if isinstance(alert.evidence, dict)
            else None
        ),
        first_seen=ensure_aware(alert.first_seen_at),
        last_seen=ensure_aware(alert.last_seen_at),
        service_name=alert.service.name if alert.service else None,
    )


def time_proximity(left: AlertNode, right: AlertNode, window_minutes: int) -> CorrelationFactor | None:
    if window_minutes <= 0:
        return None
    overlap_start = max(left.first_seen, right.first_seen)
    overlap_end = min(left.last_seen, right.last_seen)
    if overlap_end >= overlap_start:
        delta_seconds = 0.0
    else:
        delta_seconds = (overlap_start - overlap_end).total_seconds()
    window_seconds = window_minutes * 60.0
    if delta_seconds > window_seconds:
        return None
    decay = delta_seconds / (window_seconds / 2.0)
    score = max(0.2, 2.718281828 ** (-decay))
    if delta_seconds == 0:
        detail = "Both alerts were active at the same time"
    else:
        detail = f"Alerts are {int(delta_seconds)}s apart (window {window_minutes} min)"
    return CorrelationFactor("time_proximity", score, WEIGHTS["time_proximity"], detail)


def topology_factor(left: AlertNode, right: AlertNode, topology: Topology) -> CorrelationFactor | None:
    related = topology.related(left.service_id, right.service_id)
    if related is None:
        return None
    score, detail = related
    return CorrelationFactor("topology", score, WEIGHTS["topology"], detail)


def shared_resource_factor(left: AlertNode, right: AlertNode) -> CorrelationFactor | None:
    if left.target_id and left.target_id == right.target_id:
        return CorrelationFactor(
            "shared_resource", 0.9, WEIGHTS["shared_resource"], "Both alerts originate from the same telemetry target"
        )
    if left.instance and left.instance == right.instance:
        return CorrelationFactor(
            "shared_resource", 0.8, WEIGHTS["shared_resource"], f"Both alerts share host {left.instance}"
        )
    if left.job and left.job == right.job and left.instance and right.instance:
        return None
    return None


def symptom_factor(left: AlertNode, right: AlertNode) -> CorrelationFactor | None:
    if left.metric and right.metric and left.metric == right.metric and left.target_id != right.target_id:
        return CorrelationFactor(
            "symptom_relationship", 0.65, WEIGHTS["symptom_relationship"], f"Both alerts concern metric {left.metric}"
        )
    if left.rule == right.rule:
        return CorrelationFactor(
            "symptom_relationship", 0.6, WEIGHTS["symptom_relationship"], f"Same alert rule ({left.rule})"
        )
    for group in SYMPTOM_GROUPS:
        if left.rule in group and right.rule in group:
            return CorrelationFactor(
                "symptom_relationship",
                0.7,
                WEIGHTS["symptom_relationship"],
                f"{left.rule} and {right.rule} describe related symptoms",
            )
    return None


class CorrelationHistory:
    """Pairs of (service, rule) that previously appeared together in the same incident."""

    def __init__(self) -> None:
        self.service_pairs: set[frozenset[str]] = set()
        self.symptom_pairs: set[frozenset[str]] = set()

    def add(self, services: set[str], symptoms: set[str]) -> None:
        for a in services:
            for b in services:
                if a != b:
                    self.service_pairs.add(frozenset((a, b)))
        for a in symptoms:
            for b in symptoms:
                if a != b:
                    self.symptom_pairs.add(frozenset((a, b)))

    def factor(self, left: AlertNode, right: AlertNode) -> CorrelationFactor | None:
        left_symptom = f"{left.service_id or left.target_id or ''}:{left.rule}"
        right_symptom = f"{right.service_id or right.target_id or ''}:{right.rule}"
        if frozenset((left_symptom, right_symptom)) in self.symptom_pairs:
            return CorrelationFactor(
                "history", 1.0, WEIGHTS["history"], "This exact service/rule combination co-occurred in a past incident"
            )
        if left.service_id and right.service_id and frozenset((left.service_id, right.service_id)) in self.service_pairs:
            return CorrelationFactor(
                "history", 0.7, WEIGHTS["history"], "These services co-occurred in a past incident"
            )
        return None


def score_pair(
    left: AlertNode,
    right: AlertNode,
    *,
    topology: Topology,
    history: CorrelationHistory | None = None,
    window_minutes: int = 30,
    now: datetime | None = None,
) -> CorrelationResult:
    now = ensure_aware(now) if now else utcnow()
    factors: list[CorrelationFactor] = []
    temporal = time_proximity(left, right, window_minutes)
    if temporal is not None:
        factors.append(temporal)
    for candidate in (
        topology_factor(left, right, topology),
        shared_resource_factor(left, right),
        symptom_factor(left, right),
        history.factor(left, right) if history else None,
    ):
        if candidate is not None:
            factors.append(candidate)

    structural = any(factor.name != "time_proximity" for factor in factors)
    total = sum(factor.score * factor.weight for factor in factors)
    within_window = temporal is not None
    eligible = bool(structural and within_window)
    if not factors:
        return CorrelationResult(0.0, 0.0, False, False, [], "No correlation signals")

    if eligible:
        confidence = min(0.95, total + 0.05 * min(1, len(factors) - 1))
    else:
        confidence = 0.0
    ordered = sorted(factors, key=lambda f: f.contribution, reverse=True)
    summary = "; ".join(factor.detail for factor in ordered if factor.contribution > 0)
    if not structural:
        summary = (
            f"Within the time window but no structural link ({summary}); time proximity alone is not enough"
        )
    return CorrelationResult(
        score=round(total, 4),
        confidence=round(confidence, 4),
        structural=structural,
        eligible=eligible,
        factors=factors,
        summary=summary,
    )


def group_alerts(
    nodes: list[AlertNode],
    *,
    topology: Topology,
    history: CorrelationHistory | None = None,
    window_minutes: int = 30,
    min_score: float = 0.5,
    now: datetime | None = None,
) -> list[CorrelationGroup]:
    """Connected components over correlated pairs. Singletons are returned as 1-member groups."""
    now = ensure_aware(now) if now else utcnow()
    parent = {node.id: node.id for node in nodes}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    edges: list[tuple[str, str, CorrelationResult]] = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            result = score_pair(
                nodes[i],
                nodes[j],
                topology=topology,
                history=history,
                window_minutes=window_minutes,
                now=now,
            )
            if result.eligible and result.score >= min_score:
                edges.append((nodes[i].id, nodes[j].id, result))
                parent[find(nodes[i].id)] = find(nodes[j].id)

    components: dict[str, list[AlertNode]] = {}
    for node in nodes:
        components.setdefault(find(node.id), []).append(node)

    groups: list[CorrelationGroup] = []
    for members in components.values():
        member_ids = {member.id for member in members}
        member_edges = [edge for edge in edges if edge[0] in member_ids and edge[1] in member_ids]
        ordered = sorted(members, key=lambda n: (n.severity != "critical", -n.first_seen.timestamp()))
        if len(ordered) == 1:
            confidence = SEVERITY_CONFIDENCE.get(ordered[0].severity, 0.5)
            groups.append(
                CorrelationGroup(
                    alerts=ordered,
                    confidence=confidence,
                    score=0.0,
                    summary="Single alert group; no correlated alerts found.",
                    edges=[],
                )
            )
            continue
        scores = [edge[2].score for edge in member_edges]
        avg = sum(scores) / len(scores) if scores else 0.0
        confidence = min(0.95, avg + 0.05 * max(0, len(ordered) - 2))
        summary_bits = []
        for left_id, right_id, result in sorted(member_edges, key=lambda e: e[2].score, reverse=True)[:4]:
            left = next(n for n in ordered if n.id == left_id)
            right = next(n for n in ordered if n.id == right_id)
            summary_bits.append(f"{left.title} ↔ {right.title}: {result.summary}")
        groups.append(
            CorrelationGroup(
                alerts=ordered,
                confidence=confidence,
                score=round(avg, 4),
                summary=" | ".join(summary_bits),
                edges=[
                    {"from": L, "to": R, "correlation": result.as_dict()}
                    for L, R, result in member_edges
                ],
            )
        )
    groups.sort(key=lambda g: (-len(g.alerts), -g.confidence, -g.alerts[0].first_seen.timestamp()))
    return groups


# ---- persistence helpers ----------------------------------------------------------


class CorrelationEngine:
    def __init__(
        self,
        db: Session,
        *,
        window_minutes: int = 30,
        min_score: float = 0.5,
    ):
        self.db = db
        self.window_minutes = window_minutes
        self.min_score = min_score

    def topology(self) -> Topology:
        from app.models.service import Service as ServiceModel

        names = {
            str(service.id): service.name
            for service in self.db.scalars(select(ServiceModel)).all()
        }
        topology = Topology(service_names=names)
        for edge in self.db.scalars(select(ServiceDependency)).all():
            topology.add_edge(str(edge.service_id), str(edge.depends_on_service_id), names.get(str(edge.service_id)))
            topology.depends_on.setdefault(str(edge.depends_on_service_id), set())
        return topology

    def history(self) -> CorrelationHistory:
        from app.models.intelligence import IncidentAlert

        history = CorrelationHistory()
        rows = self.db.execute(
            select(IncidentAlert.incident_id, Alert.service_id, Alert.target_id, Alert.rule)
            .join(Alert, Alert.id == IncidentAlert.alert_id)
        ).all()
        by_incident: dict[Any, tuple[set[str], set[str]]] = {}
        for incident_id, service_id, target_id, rule in rows:
            services, symptoms = by_incident.setdefault(incident_id, (set(), set()))
            if service_id:
                services.add(str(service_id))
            symptoms.add(f"{service_id or target_id or ''}:{rule.value if hasattr(rule, 'value') else rule}")
        # Includes legacy single-alert incidents linked through Incident.source_alert_id.
        from app.models.incident import Incident

        legacy = self.db.execute(
            select(Incident.id, Alert.service_id, Alert.target_id, Alert.rule)
            .join(Alert, Alert.id == Incident.source_alert_id)
            .where(Incident.source_alert_id.is_not(None))
        ).all()
        for incident_id, service_id, target_id, rule in legacy:
            services, symptoms = by_incident.setdefault(incident_id, (set(), set()))
            if service_id:
                services.add(str(service_id))
            symptoms.add(f"{service_id or target_id or ''}:{rule.value if hasattr(rule, 'value') else rule}")
        for services, symptoms in by_incident.values():
            history.add(services, symptoms)
        return history

    def open_alerts(self, now: datetime | None = None) -> list[AlertNode]:
        now = ensure_aware(now) if now else utcnow()
        since = now - timedelta(minutes=self.window_minutes)
        alerts = self.db.scalars(
            select(Alert)
            .where(
                Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]),
                Alert.last_seen_at >= since,
            )
            .order_by(Alert.first_seen_at)
        ).all()
        return [node_from_alert(alert) for alert in alerts]

    def grouped(self, now: datetime | None = None) -> list[CorrelationGroup]:
        return group_alerts(
            self.open_alerts(now),
            topology=self.topology(),
            history=self.history(),
            window_minutes=self.window_minutes,
            min_score=self.min_score,
            now=now,
        )
