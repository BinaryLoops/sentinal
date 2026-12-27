"""Remediation plan generation from incident evidence.

The deterministic planner builds actions only from stored evidence: root-cause
hypotheses, linked alerts, affected services and targets, service dependencies and
knowledge references. When an LLM is configured, its proposal is treated as an
untrusted suggestion: it must reference catalog actions, registered targets inside
the incident scope, validated parameters and real evidence IDs, or it is rejected
and the deterministic plan is used instead.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.enums import RemediationActionType, RemediationPlanSource, ServiceTier
from app.models.incident import Incident
from app.models.intelligence import Investigation, ServiceDependency
from app.models.monitoring import TelemetryTarget
from app.models.remediation import ApprovedConfigChange, ServiceConfigSnapshot
from app.models.service import Service
from app.remediation.catalog import (
    ACTION_ORDER,
    catalog_description,
    spec_for,
    validate_action,
)
from app.security.prompt_guard import guard_payload
from app.services.ai_investigator import (
    AnthropicClient,
    LLMClient,
    LLMError,
    LLMOutputInvalid,
    LLMUnavailable,
    OpenAICompatibleClient,
    RootCauseAnalyzer,
    create_llm_client,
    extract_json_object,
    latest_investigation,
)

PLANNER_SYSTEM_PROMPT = """You are SENTINEL's remediation planner. You propose a remediation plan for an incident as JSON only.

Strict rules:
- Use ONLY action types from the remediation catalog and ONLY the listed parameters. Never output shell commands, scripts, file paths, or fields such as command/script/shell/exec/path/cmd.
- Every target must be a registered target listed in the incident context (use its id and kind).
- Only cite evidence_ids and knowledge_ids that appear in the context. Never invent evidence, services, targets, metrics or facts.
- Propose at most 6 ordered, minimal actions. Prefer reversible, low-impact actions first.
- Return exactly this JSON shape:
{"title": str, "summary": str, "hypotheses_considered": [str], "evidence_ids": [str], "knowledge_ids": [str],
 "actions": [{"action_type": str, "target": {"kind": str, "id": str}, "parameters": {str: any}, "rationale": str, "expected_outcome": str, "reversible": bool, "evidence_ids": [str]}],
 "preconditions": [str], "rollback_notes": str, "verification_steps": [str]}
"""


@dataclass
class PlanContext:
    incident: Incident
    hypotheses: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    knowledge_refs: list[dict[str, Any]] = field(default_factory=list)
    affected_services: list[str] = field(default_factory=list)
    affected_targets: list[str] = field(default_factory=list)
    investigation_id: uuid.UUID | None = None
    allowed_targets: list[dict[str, Any]] = field(default_factory=list)
    analysis: Any = None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _evidence_from_investigation(investigation: Investigation | None) -> list[dict[str, Any]]:
    if investigation is None:
        return []
    out: list[dict[str, Any]] = []
    for item in investigation.evidence or []:
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "id": str(item.get("id") or ""),
                "type": str(item.get("type") or "evidence"),
                "source": str(item.get("source") or ""),
                "summary": str(item.get("summary") or ""),
                "observed_at": item.get("observed_at"),
                "value": item.get("value"),
                "details": _as_dict(item.get("details")),
            }
        )
    return [e for e in out if e["id"]]


def _hypotheses_from_investigation(investigation: Investigation | None) -> list[dict[str, Any]]:
    if investigation is None:
        return []
    out: list[dict[str, Any]] = []
    for item in investigation.hypotheses or []:
        if not isinstance(item, dict):
            continue
        supporting = item.get("supporting_evidence") or item.get("supporting_evidence_ids") or []
        out.append(
            {
                "id": str(item.get("id") or ""),
                "hypothesis": str(item.get("hypothesis") or ""),
                "category": str(item.get("category") or "unknown"),
                "confidence": float(item.get("confidence") or 0.0),
                "affected_components": [str(c) for c in (item.get("affected_components") or [])],
                "supporting_evidence_ids": [
                    str(e.get("id") if isinstance(e, dict) else e) for e in supporting
                ],
                "rationale": str(item.get("rationale") or ""),
            }
        )
    return out


def build_context(
    db: Session,
    incident: Incident,
    *,
    settings: Settings | None = None,
    actor: Any | None = None,
) -> PlanContext:
    cfg = settings or get_settings()
    investigation = latest_investigation(db, incident.id)
    analysis = RootCauseAnalyzer(db, cfg).analyze(incident)

    hypotheses = _hypotheses_from_investigation(investigation)
    evidence = _evidence_from_investigation(investigation)
    if not hypotheses:
        hypotheses = [
            {
                "id": c.id,
                "hypothesis": c.hypothesis,
                "category": c.category,
                "confidence": round(c.confidence, 3),
                "affected_components": list(c.affected_components),
                "supporting_evidence_ids": [e.id for e in c.supporting],
                "rationale": c.rationale,
            }
            for c in analysis.candidates
        ]
    if not evidence:
        evidence = [
            {
                "id": e.id,
                "type": e.type,
                "source": e.source,
                "summary": e.summary,
                "observed_at": e.observed_at,
                "value": e.value,
                "details": e.details,
            }
            for e in analysis.evidence
        ]

    knowledge_refs: list[dict[str, Any]] = []
    if investigation is not None:
        for ref in investigation.knowledge_references or []:
            if isinstance(ref, dict):
                knowledge_refs.append(ref)
    if not knowledge_refs:
        try:
            from app.knowledge.retrieval import KnowledgeRetriever

            retrieval = KnowledgeRetriever(db, cfg).search_for_incident(
                incident, analysis, user=actor, top_k=3, persist=False
            )
            for ref in retrieval.references or []:
                if isinstance(ref, dict):
                    knowledge_refs.append(
                        {
                            "document_id": ref.get("document_id"),
                            "title": ref.get("title") or ref.get("document_title") or "",
                            "version": ref.get("version"),
                            "score": ref.get("score"),
                            "snippet": ref.get("snippet") or ref.get("content") or "",
                        }
                    )
        except Exception:  # noqa: BLE001 - knowledge lookup must not block planning
            knowledge_refs = []

    hypotheses.sort(key=lambda h: h.get("confidence", 0.0), reverse=True)
    context = PlanContext(
        incident=incident,
        hypotheses=hypotheses,
        evidence=evidence,
        knowledge_refs=knowledge_refs,
        affected_services=list(analysis.affected_services),
        affected_targets=list(analysis.affected_targets),
        investigation_id=investigation.id if investigation else None,
        analysis=analysis,
    )
    context.allowed_targets = _allowed_targets(db, incident, analysis)
    return context


def _allowed_targets(db: Session, incident: Incident, analysis: Any) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add_service(service: Service | None) -> None:
        if service is None or ("service", str(service.id)) in seen:
            return
        seen.add(("service", str(service.id)))
        targets.append(
            {
                "kind": "service",
                "id": str(service.id),
                "name": service.name,
                "environment": service.environment.value,
                "tier": service.tier.value,
            }
        )

    def add_container(target: TelemetryTarget | None) -> None:
        if target is None or ("container", str(target.id)) in seen:
            return
        seen.add(("container", str(target.id)))
        targets.append(
            {
                "kind": "container",
                "id": str(target.id),
                "name": target.name,
                "environment": target.environment.value,
                "tier": None,
            }
        )

    service_ids: list[str] = []
    if incident.service_id:
        service_ids.append(str(incident.service_id))
    for sid in analysis.affected_services:
        if str(sid) not in service_ids:
            service_ids.append(str(sid))
    for sid in service_ids:
        try:
            add_service(db.get(Service, uuid.UUID(str(sid))))
        except ValueError:
            continue
    if incident.service is not None:
        add_service(incident.service)

    target_ids: list[str] = list(analysis.affected_targets)
    for service in list(db.scalars(select(Service).where(Service.id.in_([uuid.UUID(s) for s in service_ids if _is_uuid(s)])))):
        if service.telemetry_target is not None and service.telemetry_target.kind.value == "container":
            add_container(service.telemetry_target)
    for tid in target_ids:
        if _is_uuid(tid):
            target = db.get(TelemetryTarget, uuid.UUID(tid))
            if target is not None and target.kind.value == "container":
                add_container(target)
    return targets


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _top_hypothesis(context: PlanContext) -> dict[str, Any] | None:
    if not context.hypotheses:
        return None
    return max(context.hypotheses, key=lambda h: h.get("confidence", 0.0))


def _keyword_action_types(text: str) -> list[RemediationActionType]:
    lowered = text.lower()
    found: list[RemediationActionType] = []
    if re.search(r"\b(restart|crash|unhealthy|down|availability|oom|oomkilled)\b", lowered):
        found.append(RemediationActionType.restart_service)
    if re.search(r"\b(scale|capacity|saturat|overload|cpu|memory|latency|throughput|replica)\b", lowered):
        found.append(RemediationActionType.scale_service)
    if re.search(r"\b(cache|flush|evict|stale data)\b", lowered):
        found.append(RemediationActionType.clear_temp_cache)
    if re.search(r"\b(rotat|certificate|credential|secret expiry|tls)\b", lowered):
        found.append(RemediationActionType.rotate_service)
    if re.search(r"\b(rollback|restore|config|drift|deploy|deployment)\b", lowered):
        found.append(RemediationActionType.restore_config)
    return found


@dataclass
class Candidate:
    action_type: RemediationActionType
    target_kind: str
    target_id: str | None
    target_name: str
    parameters: dict[str, Any]
    rationale: str
    evidence_ids: list[str] = field(default_factory=list)
    knowledge_ids: list[str] = field(default_factory=list)


def _service_for(context: PlanContext, db: Session) -> Service | None:
    if context.incident.service is not None:
        return context.incident.service
    if context.incident.service_id:
        return db.get(Service, context.incident.service_id)
    for target in context.allowed_targets:
        if target["kind"] == "service":
            return db.get(Service, uuid.UUID(target["id"]))
    return None


def _choose_target_for(
    context: PlanContext, action_type: RemediationActionType, db: Session
) -> tuple[str, str | None, str] | None:
    service = _service_for(context, db)
    containers = [t for t in context.allowed_targets if t["kind"] == "container"]
    if action_type == RemediationActionType.restart_container:
        if containers:
            t = containers[0]
            return "container", t["id"], t["name"]
        return None
    if service is not None:
        return "service", str(service.id), service.name
    services = [t for t in context.allowed_targets if t["kind"] == "service"]
    if services:
        t = services[0]
        return "service", t["id"], t["name"]
    return None


def _make_candidate(
    context: PlanContext,
    db: Session,
    action_type: RemediationActionType,
    *,
    params: dict[str, Any] | None = None,
    rationale: str = "",
    evidence_ids: list[str] | None = None,
    knowledge_ids: list[str] | None = None,
    prefer_container: bool = False,
) -> Candidate | None:
    service = _service_for(context, db)
    target_kind = "service"
    target_id: str | None = None
    target_name = ""
    if action_type == RemediationActionType.restart_service and prefer_container:
        containers = [t for t in context.allowed_targets if t["kind"] == "container"]
        if containers:
            return _make_candidate(
                context,
                db,
                RemediationActionType.restart_container,
                rationale=rationale,
                evidence_ids=evidence_ids,
                knowledge_ids=knowledge_ids,
            )
    chosen = _choose_target_for(context, action_type, db)
    if chosen is None:
        return None
    target_kind, target_id, target_name = chosen
    parameters = dict(params or {})

    if action_type == RemediationActionType.restart_service:
        parameters = {"graceful": True, "drain_seconds": 10}
    elif action_type == RemediationActionType.restart_container:
        parameters = {"timeout_seconds": 60}
    elif action_type == RemediationActionType.scale_service:
        parameters = {"replicas": int(params.get("replicas", 2)) if params else 2}
    elif action_type == RemediationActionType.clear_temp_cache:
        service_name = (target_name or "service").lower()
        cache_name = re.sub(r"[^a-z0-9_-]", "-", service_name).strip("-")
        if not cache_name or not cache_name[0].isalpha():
            cache_name = f"svc-{cache_name or 'cache'}"
        parameters = {"cache_name": cache_name[:56] + "-tmp", "scope": "temporary"}
    elif action_type == RemediationActionType.rotate_service:
        parameters = {"procedure": params.get("procedure", "rolling_restart") if params else "rolling_restart"}
    elif action_type == RemediationActionType.restore_config:
        service_uuid = uuid.UUID(target_id) if target_kind == "service" and target_id and _is_uuid(target_id) else None
        snapshot = None
        if service_uuid is not None:
            snapshot = db.scalar(
                select(ServiceConfigSnapshot)
                .where(
                    ServiceConfigSnapshot.service_id == service_uuid,
                    ServiceConfigSnapshot.is_known_good.is_(True),
                )
                .order_by(ServiceConfigSnapshot.created_at.desc())
                .limit(1)
            )
        if snapshot is None:
            return None
        parameters = {"config_version": snapshot.version_label}
    elif action_type == RemediationActionType.apply_config_change:
        service_uuid = uuid.UUID(target_id) if target_kind == "service" and target_id and _is_uuid(target_id) else None
        change = None
        if service_uuid is not None:
            change = db.scalar(
                select(ApprovedConfigChange)
                .where(ApprovedConfigChange.service_id == service_uuid, ApprovedConfigChange.approved.is_(True))
                .order_by(ApprovedConfigChange.created_at.desc())
                .limit(1)
            )
        if change is None:
            return None
        parameters = {"change_key": change.change_key}

    return Candidate(
        action_type=action_type,
        target_kind=target_kind,
        target_id=target_id,
        target_name=target_name,
        parameters=parameters,
        rationale=rationale or f"{action_type.value} is supported by the incident evidence.",
        evidence_ids=list(evidence_ids or []),
        knowledge_ids=list(knowledge_ids or []),
    )


def deterministic_candidates(context: PlanContext, db: Session) -> list[Candidate]:
    candidates: list[Candidate] = []
    top = _top_hypothesis(context)
    hypothesis_ids = [str(e) for e in (top.get("supporting_evidence_ids", []) if top else [])]
    text_parts = [h.get("hypothesis", "") + " " + h.get("rationale", "") for h in context.hypotheses[:3]]
    combined = " ".join(text_parts)
    knowledge_ids = [
        str(ref.get("document_id") or ref.get("id") or "")
        for ref in context.knowledge_refs
        if ref.get("document_id") or ref.get("id")
    ]
    knowledge_text = " ".join(
        str(ref.get("title") or "") + " " + str(ref.get("snippet") or "") for ref in context.knowledge_refs
    )

    category = (top or {}).get("category", "")
    has_container_evidence = any(
        "container" in (e.get("source", "") + " " + json.dumps(e.get("details") or {})).lower()
        for e in context.evidence
    ) or bool([t for t in context.allowed_targets if t["kind"] == "container"] and "container" in combined.lower())

    ordered: list[tuple[RemediationActionType, bool]] = []
    if category in ("availability_failure", "service_outage", "crash"):
        ordered.append((RemediationActionType.restart_service, has_container_evidence))
    if category in ("resource_saturation", "resource_exhaustion", "capacity", "performance_degradation"):
        ordered.append((RemediationActionType.scale_service, False))
        if "cache" in combined.lower():
            ordered.append((RemediationActionType.clear_temp_cache, False))
    if category in ("configuration_drift", "deployment_failure", "config_error"):
        ordered.append((RemediationActionType.restore_config, False))
        ordered.append((RemediationActionType.apply_config_change, False))
    if category in ("certificate_expiry", "credential_expiry", "security"):
        ordered.append((RemediationActionType.rotate_service, False))
    if category in ("dependency_failure", "upstream_failure"):
        ordered.append((RemediationActionType.restart_service, False))

    for action_type in _keyword_action_types(combined):
        if action_type == RemediationActionType.restore_config:
            ordered.append((RemediationActionType.restore_config, False))
            ordered.append((RemediationActionType.apply_config_change, False))
        else:
            ordered.append((action_type, has_container_evidence and action_type == RemediationActionType.restart_service))
    for action_type in _keyword_action_types(knowledge_text):
        if action_type == RemediationActionType.restore_config:
            ordered.append((RemediationActionType.restore_config, False))
        else:
            ordered.append((action_type, False))

    seen: set[tuple[str, str, str, str]] = set()
    for action_type, prefer_container in ordered:
        params: dict[str, Any] = {}
        if action_type == RemediationActionType.scale_service and "cpu" not in combined.lower() and "memory" not in combined.lower():
            params = {"replicas": 2}
        candidate = _make_candidate(
            context,
            db,
            action_type,
            params=params,
            rationale=f"Derived from {'hypothesis: ' + top['hypothesis'] if top else 'incident evidence'}.",
            evidence_ids=hypothesis_ids or [e["id"] for e in context.evidence[:3]],
            knowledge_ids=knowledge_ids[:3],
            prefer_container=prefer_container,
        )
        if candidate is None:
            continue
        key = (
            candidate.action_type.value,
            candidate.target_kind,
            candidate.target_id or candidate.target_name,
            json.dumps(candidate.parameters, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
        if len(candidates) >= 4:
            break
    return candidates


def validate_actions(
    db: Session,
    raw_actions: Any,
    *,
    allowed_targets: list[dict[str, Any]] | None = None,
    max_actions: int = 6,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate a list of proposed actions. Returns (validated actions, errors)."""
    errors: list[dict[str, Any]] = []
    validated: list[dict[str, Any]] = []
    if not isinstance(raw_actions, list) or not raw_actions:
        return [], [{"code": "actions.empty", "field": "actions", "message": "A plan must contain at least one action."}]
    if len(raw_actions) > max_actions:
        return [], [
            {
                "code": "actions.too_many",
                "field": "actions",
                "message": f"A plan may contain at most {max_actions} actions.",
            }
        ]
    allowed_keys = {(t["kind"], t["id"]) for t in (allowed_targets or [])}
    for index, raw in enumerate(raw_actions, start=1):
        if not isinstance(raw, dict):
            errors.append({"code": "action.invalid", "field": f"actions[{index}]", "message": "Action must be an object."})
            continue
        target = raw.get("target")
        if isinstance(target, dict):
            raw = {**raw, "target_kind": target.get("kind") or raw.get("target_kind"), "target_id": target.get("id") or raw.get("target_id"), "target_name": target.get("name") or raw.get("target_name")}
        result = validate_action(db, raw)
        action_errors = result.get("errors", [])
        if allowed_targets is not None and result.get("target_id"):
            if (result.get("target_kind"), str(result.get("target_id"))) not in allowed_keys:
                action_errors = action_errors + [
                    {
                        "code": "target.out_of_scope",
                        "field": "target",
                        "message": "Target is not part of the incident's affected resources.",
                    }
                ]
        if action_errors or not result.get("valid"):
            for err in action_errors:
                errors.append({**err, "field": f"actions[{index}].{err.get('field', '')}".rstrip("."), "action_index": index})
            continue
        spec = result["spec"]
        validated.append(
            {
                "sequence": index,
                "action_type": result["action_type"],
                "target_kind": result["target_kind"],
                "target_id": result["target_id"],
                "target_name": result["target_name"],
                "target_environment": result.get("target_environment"),
                "target_tier": result.get("target_tier"),
                "parameters": result["parameters"],
                "description": spec.description,
                "rationale": str(raw.get("rationale") or spec.description)[:2000],
                "reversible": spec.reversible,
                "data_loss_potential": spec.data_loss_potential,
                "availability_impact": spec.availability_impact,
                "maintenance_required": spec.maintenance_required,
                "estimated_duration_seconds": spec.estimated_duration_seconds,
                "required_permissions": list(spec.required_permissions),
                "evidence_ids": [str(e) for e in (raw.get("evidence_ids") or []) if isinstance(e, (str, int))],
                "knowledge_ids": [str(k) for k in (raw.get("knowledge_ids") or []) if isinstance(k, (str, int))],
                "expected_outcome": str(raw.get("expected_outcome") or "")[:1000],
            }
        )
    return validated, errors


def _fallback_target_for_service(context: PlanContext, db: Session, service_id: str | None) -> dict[str, str] | None:
    if service_id:
        for target in context.allowed_targets:
            if target["kind"] == "service" and target["id"] == service_id:
                return target
    service = _service_for(context, db)
    if service is None:
        return None
    return next(
        (t for t in context.allowed_targets if t["kind"] == "service" and t["id"] == str(service.id)),
        None,
    )


def validate_ai_proposal(
    db: Session, proposal: dict[str, Any], context: PlanContext
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(proposal, dict):
        return None, [{"code": "proposal.invalid", "field": "proposal", "message": "Proposal must be an object."}]
    for forbidden in ("command", "script", "shell", "exec", "cmd", "patch"):
        if forbidden in proposal:
            errors.append(
                {
                    "code": "proposal.forbidden_field",
                    "field": forbidden,
                    "message": f"Field '{forbidden}' is not allowed in an AI remediation proposal.",
                }
            )
    allowed_evidence = {e["id"] for e in context.evidence}
    allowed_knowledge = {
        str(ref.get("document_id") or ref.get("id"))
        for ref in context.knowledge_refs
        if ref.get("document_id") or ref.get("id")
    }
    for key, allowed in (("evidence_ids", allowed_evidence), ("knowledge_ids", allowed_knowledge)):
        values = proposal.get(key) or []
        if not isinstance(values, list):
            errors.append({"code": "proposal.invalid", "field": key, "message": f"{key} must be a list."})
            continue
        unknown = [str(v) for v in values if str(v) not in allowed]
        if unknown:
            errors.append(
                {
                    "code": "evidence.fabricated",
                    "field": key,
                    "message": f"Unknown reference(s): {', '.join(unknown)}.",
                }
            )
    raw_actions = proposal.get("actions")
    if isinstance(raw_actions, list):
        for index, action in enumerate(raw_actions, start=1):
            if not isinstance(action, dict):
                continue
            action_evidence = action.get("evidence_ids") or []
            if not isinstance(action_evidence, list):
                errors.append(
                    {
                        "code": "proposal.invalid",
                        "field": f"actions[{index}].evidence_ids",
                        "message": "evidence_ids must be a list.",
                    }
                )
                continue
            unknown = [str(v) for v in action_evidence if str(v) not in allowed_evidence]
            if unknown:
                errors.append(
                    {
                        "code": "evidence.fabricated",
                        "field": f"actions[{index}].evidence_ids",
                        "message": f"Unknown evidence reference(s): {', '.join(unknown)}.",
                    }
                )
            raw_target = action.get("target")
            if isinstance(raw_target, dict) and raw_target.get("kind") == "service" and raw_target.get("id"):
                if not any(
                    t["kind"] == "service" and t["id"] == str(raw_target.get("id")) for t in context.allowed_targets
                ):
                    if not any(t["kind"] == "service" and t["name"] == str(raw_target.get("name") or "") for t in context.allowed_targets):
                        errors.append(
                            {
                                "code": "target.out_of_scope",
                                "field": f"actions[{index}].target",
                                "message": "AI proposed a target outside the incident's affected resources.",
                            }
                        )
    validated, action_errors = validate_actions(
        db, raw_actions, allowed_targets=context.allowed_targets
    )
    errors.extend(action_errors)
    if errors:
        return None, errors
    return {
        "title": str(proposal.get("title") or "")[:240],
        "summary": str(proposal.get("summary") or "")[:2000],
        "hypotheses_considered": [str(h) for h in (proposal.get("hypotheses_considered") or [])][:8],
        "evidence_ids": [str(e) for e in (proposal.get("evidence_ids") or [])],
        "knowledge_ids": [str(k) for k in (proposal.get("knowledge_ids") or [])],
        "preconditions": [str(p) for p in (proposal.get("preconditions") or [])][:10],
        "rollback_notes": str(proposal.get("rollback_notes") or "")[:2000],
        "verification_steps": [str(v) for v in (proposal.get("verification_steps") or [])][:10],
        "actions": validated,
    }, []


def generate_ai_proposal(
    db: Session,
    context: PlanContext,
    *,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    client = llm_client or create_llm_client(cfg)
    payload = {
        "incident": {
            "reference": context.incident.reference,
            "title": context.incident.title,
            "summary": context.incident.summary,
            "severity": context.incident.severity.value,
            "status": context.incident.status.value,
        },
        "catalog": catalog_description(),
        "targets": context.allowed_targets,
        "hypotheses": context.hypotheses[:5],
        "evidence": [
            {"id": e["id"], "type": e["type"], "source": e["source"], "summary": e["summary"]}
            for e in context.evidence[:20]
        ],
        "knowledge": [
            {
                "document_id": ref.get("document_id") or ref.get("id"),
                "title": ref.get("title") or "",
                "snippet": str(ref.get("snippet") or "")[:600],
            }
            for ref in context.knowledge_refs[:5]
        ],
    }
    payload, injection_findings = guard_payload(payload)
    if injection_findings:
        payload["untrusted_content_findings"] = injection_findings
    raw = client.complete(PLANNER_SYSTEM_PROMPT, json.dumps(payload, default=str))
    proposal = extract_json_object(raw)
    return proposal


def build_plan_content(
    db: Session,
    context: PlanContext,
    actions: list[dict[str, Any]],
    *,
    source: RemediationPlanSource,
    ai_proposal: dict[str, Any] | None,
    policy_decision: dict[str, Any] | None,
    risk_explanation: dict[str, Any] | None,
    ai_title: str = "",
    ai_summary: str = "",
    ai_preconditions: list[str] | None = None,
    ai_verification: list[str] | None = None,
    ai_rollback: str = "",
) -> dict[str, Any]:
    incident = context.incident
    top = _top_hypothesis(context)
    targets: list[dict[str, Any]] = []
    seen_targets: set[tuple[str, str | None]] = set()
    for action in actions:
        key = (action["target_kind"], action["target_id"])
        if key in seen_targets:
            continue
        seen_targets.add(key)
        targets.append(
            {
                "kind": action["target_kind"],
                "id": action["target_id"],
                "name": action["target_name"],
                "environment": action.get("target_environment"),
                "tier": action.get("target_tier"),
            }
        )

    hypotheses = context.hypotheses[:5]
    hypothesis_evidence = (
        [str(e) for e in top.get("supporting_evidence_ids", [])] if top else []
    )
    for action in actions:
        if not action.get("evidence_ids"):
            action["evidence_ids"] = hypothesis_evidence[:3] or [e["id"] for e in context.evidence[:3]]
        if not action.get("knowledge_ids"):
            action["knowledge_ids"] = [
                str(ref.get("document_id") or ref.get("id"))
                for ref in context.knowledge_refs[:3]
                if ref.get("document_id") or ref.get("id")
            ]

    preconditions: list[dict[str, Any]] = [
        {
            "key": "incident_open",
            "description": "Incident is still open and has not changed since the plan was generated.",
            "verified": incident.status.value not in ("resolved", "closed"),
        },
        {
            "key": "targets_registered",
            "description": "All target resources exist and are registered in SENTINEL.",
            "verified": True,
        },
    ]
    if top is not None:
        preconditions.append(
            {
                "key": "diagnosis_confidence",
                "description": "Diagnosis confidence is at least 0.40 for the leading hypothesis.",
                "verified": float(top.get("confidence") or 0.0) >= 0.4,
            }
        )
    for index, reason in enumerate(ai_preconditions or [], start=1):
        preconditions.append({"key": f"ai_precondition_{index}", "description": reason[:500], "verified": False})

    expected_outcomes: list[str] = []
    for action in actions:
        outcome = action.get("expected_outcome") or _default_outcome(action)
        expected_outcomes.append(f"{action['target_name']}: {outcome}")

    permissions: list[str] = []
    for action in actions:
        for permission in action.get("required_permissions", []):
            if permission not in permissions:
                permissions.append(permission)
    if policy_decision and policy_decision.get("approval_required"):
        for permission in ("remediation.approve", "remediation.execute"):
            if permission not in permissions:
                permissions.append(permission)

    dependencies: list[dict[str, Any]] = []
    for index, action in enumerate(actions):
        deps = []
        if index > 0:
            deps.append(actions[index - 1]["sequence"])
        if action["action_type"] == RemediationActionType.restart_service.value and index == 0:
            pass
        dependencies.append(
            {
                "sequence": action["sequence"],
                "action_type": action["action_type"],
                "depends_on_sequences": deps,
                "description": (
                    "Run only after the preceding action succeeded and verification passed."
                    if deps
                    else "No preceding action; policy approval and preconditions must be satisfied."
                ),
            }
        )
    service_target = next((t for t in targets if t["kind"] == "service"), None)
    if service_target is not None and _is_uuid(service_target["id"]):
        dependents = list(
            db.scalars(
                select(ServiceDependency).where(
                    ServiceDependency.depends_on_service_id == uuid.UUID(service_target["id"])
                )
            )
        )
        if dependents:
            dependent_names = []
            for dep in dependents:
                svc = db.get(Service, dep.service_id)
                if svc is not None:
                    dependent_names.append(svc.name)
            dependencies.append(
                {
                    "sequence": None,
                    "action_type": "service_dependency",
                    "description": "Dependent services to watch during and after execution.",
                    "dependents": sorted(dependent_names),
                }
            )

    rollback_steps: list[dict[str, Any]] = []
    for action in actions:
        spec = spec_for(action["action_type"])
        rollback_steps.append(
            {
                "sequence": action["sequence"],
                "action_type": action["action_type"],
                "target_name": action["target_name"],
                "reversible": action["reversible"],
                "steps": spec.rollback if spec else "Manual rollback required without automation.",
            }
        )
    rollback_strategy = {
        "fully_reversible": all(a["reversible"] for a in actions),
        "steps": rollback_steps,
        "notes": ai_rollback[:1000] if ai_rollback else "",
    }

    verification: list[dict[str, Any]] = []
    for action in actions:
        verification.append(
            {
                "step": len(verification) + 1,
                "after_sequence": action["sequence"],
                "description": f"Confirm {action['target_name']} is healthy after {action['action_type']}.",
                "check": f"service_health:{action['target_name']}",
                "expected": "Health checks pass and the triggering alert condition clears.",
            }
        )
    verification.append(
        {
            "step": len(verification) + 1,
            "after_sequence": None,
            "description": "Confirm the incident's alerts stop firing and the incident can be resolved.",
            "check": "incident_alerts_clear",
            "expected": "No active alerts remain for the incident.",
        }
    )
    for index, step in enumerate(ai_verification or [], start=1):
        verification.append(
            {
                "step": len(verification) + 1,
                "after_sequence": None,
                "description": step[:500],
                "check": f"ai_verification_{index}",
                "expected": "Verified by the responder.",
            }
        )

    evidence_refs: list[dict[str, Any]] = []
    cited_evidence = {e for a in actions for e in a.get("evidence_ids", [])} or hypothesis_evidence
    for item in context.evidence:
        if item["id"] in cited_evidence or len(evidence_refs) < 3:
            evidence_refs.append(
                {
                    "type": "evidence",
                    "id": item["id"],
                    "source": item.get("source", ""),
                    "summary": item.get("summary", ""),
                    "observed_at": item.get("observed_at"),
                }
            )
    for ref in context.knowledge_refs:
        ref_id = ref.get("document_id") or ref.get("id")
        evidence_refs.append(
            {
                "type": "knowledge",
                "id": str(ref_id) if ref_id else "",
                "title": ref.get("title") or "",
                "version": ref.get("version"),
                "score": ref.get("score"),
                "snippet": str(ref.get("snippet") or "")[:500],
            }
        )
    for alert_id in _linked_alert_refs(db, incident.id):
        if not any(r["type"] == "alert" and r["id"] == alert_id["id"] for r in evidence_refs):
            evidence_refs.append(alert_id)

    first_action = actions[0]["action_type"].replace("_", " ") if actions else "no safe action"
    title = ai_title or f"Remediation for {incident.reference}: {first_action}"
    if actions:
        summary = ai_summary or (
            f"{len(actions)} step(s) addressing {first_action} on "
            f"{', '.join(t['name'] for t in targets[:3])}. "
            + (f"Leading hypothesis: {top['hypothesis']}" if top else "No leading hypothesis was available.")
        )
    else:
        summary = "No safe remediation action could be derived from the available evidence; a human investigation is required."
    return {
        "title": title[:240],
        "summary": summary,
        "root_cause_hypothesis": top.get("hypothesis") if top else None,
        "hypothesis_category": top.get("category") if top else None,
        "hypothesis_confidence": float(top.get("confidence")) if top and top.get("confidence") is not None else None,
        "diagnosis_confidence": float(top.get("confidence")) if top and top.get("confidence") is not None else None,
        "target_resources": targets,
        "preconditions": preconditions,
        "expected_outcomes": expected_outcomes,
        "required_permissions": permissions,
        "dependencies": dependencies,
        "rollback_strategy": rollback_strategy,
        "verification_strategy": verification,
        "evidence_refs": evidence_refs,
    }


def _linked_alert_refs(db: Session, incident_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.models.intelligence import IncidentAlert

    links = list(db.scalars(select(IncidentAlert).where(IncidentAlert.incident_id == incident_id)))
    return [
        {
            "type": "alert",
            "id": str(link.alert_id),
            "title": "linked alert",
            "role": link.role,
            "score": link.correlation_score,
        }
        for link in links
    ]


def _default_outcome(action: dict[str, Any]) -> str:
    outcomes = {
        RemediationActionType.restart_service.value: "Service instances restart and health checks recover.",
        RemediationActionType.restart_container.value: "Container restarts cleanly and telemetry resumes.",
        RemediationActionType.scale_service.value: "Additional capacity relieves saturation.",
        RemediationActionType.clear_temp_cache.value: "Stale temporary cache entries are removed and rebuilt.",
        RemediationActionType.rotate_service.value: "Service is rotated onto healthy instances or credentials.",
        RemediationActionType.restore_config.value: "Service runs the known-good configuration snapshot.",
        RemediationActionType.apply_config_change.value: "Pre-approved configuration change is applied.",
    }
    return outcomes.get(action["action_type"], "Action completes successfully.")


def incident_fingerprint(db: Session, incident: Incident) -> str:
    from app.models.alert import Alert
    from app.models.intelligence import IncidentAlert

    links = list(
        db.scalars(
            select(IncidentAlert)
            .where(IncidentAlert.incident_id == incident.id)
            .order_by(IncidentAlert.alert_id.asc())
        )
    )
    alert_ids = [link.alert_id for link in links]
    alerts = list(db.scalars(select(Alert).where(Alert.id.in_(alert_ids)).order_by(Alert.id.asc()))) if alert_ids else []
    investigation = latest_investigation(db, incident.id)
    service = incident.service or (db.get(Service, incident.service_id) if incident.service_id else None)
    snapshot = {
        "incident_id": str(incident.id),
        "status": incident.status.value,
        "severity": incident.severity.value,
        "updated_at": incident.updated_at.isoformat() if incident.updated_at else None,
        "service_id": str(incident.service_id) if incident.service_id else None,
        "service_status": service.status.value if service is not None else None,
        "service_last_checked_at": service.last_checked_at.isoformat()
        if service is not None and service.last_checked_at
        else None,
        "investigation_id": str(investigation.id) if investigation else None,
        "investigation_created_at": investigation.created_at.isoformat() if investigation and investigation.created_at else None,
        "alerts": [
            {"id": str(a.id), "status": a.status.value, "last_seen_at": a.last_seen_at.isoformat() if a.last_seen_at else None}
            for a in alerts
        ],
    }
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8")).hexdigest()
    return digest
