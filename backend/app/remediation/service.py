"""Remediation orchestration: planning, policy evaluation, approvals, execution and audit."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models.enums import (
    IncidentEventType,
    IncidentStatus,
    RemediationActionStatus,
    RemediationActionType,
    RemediationApprovalStatus,
    RemediationExecutionStatus,
    RemediationPlanSource,
    RemediationPlanStatus,
    RemediationPolicyDecision,
    RemediationRiskLevel,
)
from app.models.incident import Incident, IncidentEvent
from app.models.remediation import (
    ApprovedConfigChange,
    RemediationAction,
    RemediationApproval,
    RemediationAuditLog,
    RemediationExecution,
    RemediationPlan,
    RemediationPolicy,
    ServiceConfigSnapshot,
)
from app.models.service import Service
from app.models.user import User
from app.remediation import adapters as adapter_module
from app.remediation.digest import plan_digest
from app.remediation.catalog import validate_action
from app.remediation.planner import (
    build_context,
    build_plan_content,
    deterministic_candidates,
    generate_ai_proposal,
    incident_fingerprint,
    validate_actions,
    validate_ai_proposal,
)
from app.remediation.policy import (
    DEFAULT_POLICY_NAME,
    default_policy_values,
    enabled_policies,
    ensure_default_policy,
    evaluate_policy,
    validate_policy_payload,
)
from app.remediation.risk import risk_at_least
from app.security.permissions import Permission, canonical_role, has_permission, role_aliases
from app.services.ai_investigator import LLMError, LLMUnavailable

PLAN_ACTIVE_STATUSES = (
    RemediationPlanStatus.pending_approval,
    RemediationPlanStatus.approved,
)
TECHNICAL_FIELDS = ("command", "script", "shell", "exec", "cmd", "path", "patch")


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    db: Session,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    *,
    plan: RemediationPlan | None = None,
    incident_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> RemediationAuditLog:
    entry = RemediationAuditLog(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else "system",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        plan_id=plan.id if plan else None,
        incident_id=incident_id if incident_id is not None else (plan.incident_id if plan else None),
        details=details or {},
    )
    db.add(entry)
    db.flush()
    return entry


def _incident_event(
    db: Session,
    incident_id: uuid.UUID,
    event_type: IncidentEventType,
    message: str,
    *,
    actor: User | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        IncidentEvent(
            incident_id=incident_id,
            event_type=event_type,
            message=message,
            actor_id=actor.id if actor else None,
            event_metadata=metadata or {},
        )
    )


def _plan_query():
    return (
        select(RemediationPlan)
        .options(
            selectinload(RemediationPlan.actions),
            selectinload(RemediationPlan.approval),
            selectinload(RemediationPlan.executions),
        )
        .execution_options(populate_existing=True)
    )


def load_plan(db: Session, plan_id: uuid.UUID) -> RemediationPlan:
    plan = db.scalar(_plan_query().where(RemediationPlan.id == plan_id))
    if plan is None:
        raise NotFoundError("Remediation plan not found")
    return plan


def _sanitize_proposal(raw: Any) -> Any:
    """Keep a bounded, safe copy of a rejected AI proposal for display (no executable fields)."""
    if not isinstance(raw, dict):
        return {"title": str(raw)[:300]}
    cleaned_actions = []
    for action in (raw.get("actions") or [])[:8] if isinstance(raw.get("actions"), list) else []:
        if not isinstance(action, dict):
            continue
        cleaned_actions.append(
            {
                key: value
                for key, value in action.items()
                if key not in TECHNICAL_FIELDS and not isinstance(value, (bytes, bytearray))
            }
        )
    return {
        "title": str(raw.get("title") or "")[:240],
        "summary": str(raw.get("summary") or "")[:1000],
        "actions": cleaned_actions,
    }


def _policy_decision_deny_no_actions(now: datetime) -> dict[str, Any]:
    return {
        "decision": RemediationPolicyDecision.deny.value,
        "approval_required": False,
        "policy_id": None,
        "policy_name": None,
        "approver_roles": [],
        "allow_self_approval": False,
        "reasons": [
            {
                "code": "planner.no_actions",
                "rule": "planner",
                "outcome": "deny",
                "message": "No safe remediation action could be derived from stored evidence; human investigation is required.",
                "policy_id": None,
                "policy_name": None,
            }
        ],
        "checks": [],
        "evaluated_at": now.isoformat(),
        "risk_level": RemediationRiskLevel.low.value,
        "risk_score": 0.0,
    }


def generate_plan(
    db: Session,
    incident_id: uuid.UUID,
    actor: User,
    *,
    source: str = RemediationPlanSource.deterministic.value,
    idempotency_key: str | None = None,
    settings: Settings | None = None,
    llm_client: Any | None = None,
) -> RemediationPlan:
    if not has_permission(actor, Permission.REMEDIATION_PLAN):
        raise ForbiddenError("Only administrators and operators can generate remediation plans.")
    if idempotency_key:
        existing = db.scalar(_plan_query().where(RemediationPlan.idempotency_key == idempotency_key))
        if existing is not None:
            if existing.incident_id != incident_id:
                raise ConflictError("Idempotency key was already used for a different incident.")
            return existing

    incident = db.get(Incident, incident_id)
    if incident is None:
        raise NotFoundError("Incident not found")
    if incident.status in (IncidentStatus.resolved, IncidentStatus.closed):
        raise BadRequestError("Incident is resolved or closed; no remediation plan can be generated.")

    try:
        source_enum = RemediationPlanSource(source)
    except ValueError as exc:
        raise BadRequestError("Unsupported plan source. Use 'deterministic' or 'ai'.") from exc

    now = _now()
    context = build_context(db, incident, settings=settings, actor=actor)
    ai_record: dict[str, Any] | None = None
    ai_plan: dict[str, Any] | None = None
    ai_errors: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    validation_errors: list[dict[str, Any]] = []

    if source_enum == RemediationPlanSource.ai:
        try:
            raw_proposal = generate_ai_proposal(db, context, settings=settings, llm_client=llm_client)
            ai_plan, ai_errors = validate_ai_proposal(db, raw_proposal, context)
            if ai_errors or ai_plan is None:
                ai_record = {
                    "status": "rejected",
                    "errors": ai_errors,
                    "proposal": _sanitize_proposal(raw_proposal),
                }
            else:
                ai_record = {
                    "status": "accepted",
                    "hypotheses_considered": ai_plan["hypotheses_considered"],
                    "evidence_ids": ai_plan["evidence_ids"],
                    "knowledge_ids": ai_plan["knowledge_ids"],
                    "actions": [
                        {
                            "sequence": a["sequence"],
                            "action_type": a["action_type"],
                            "target_name": a["target_name"],
                            "parameters": a["parameters"],
                        }
                        for a in ai_plan["actions"]
                    ],
                }
                actions = ai_plan["actions"]
        except LLMUnavailable as exc:
            ai_record = {"status": "unavailable", "error": str(exc)}
        except LLMError as exc:
            ai_record = {"status": "error", "error": str(exc)}
        if ai_plan is None:
            source_enum = RemediationPlanSource.deterministic

    if source_enum == RemediationPlanSource.deterministic:
        candidates = deterministic_candidates(context, db)
        raw_actions = [
            {
                "action_type": candidate.action_type.value,
                "target": {
                    "kind": candidate.target_kind,
                    "id": candidate.target_id,
                    "name": candidate.target_name,
                },
                "parameters": candidate.parameters,
                "rationale": candidate.rationale,
                "evidence_ids": candidate.evidence_ids,
                "knowledge_ids": candidate.knowledge_ids,
            }
            for candidate in candidates
        ]
        if raw_actions:
            actions, validation_errors = validate_actions(
                db, raw_actions, allowed_targets=context.allowed_targets
            )
        if not actions:
            validation_errors = validation_errors or [
                {
                    "code": "planner.no_actions",
                    "field": "actions",
                    "message": "No safe remediation action could be derived from stored evidence.",
                }
            ]

    diagnosis_confidence = context.hypotheses[0]["confidence"] if context.hypotheses else None
    if actions:
        from app.remediation.risk import score_plan

        risk = score_plan(db, incident.id, actions, diagnosis_confidence=diagnosis_confidence, now=now)
        risk_level = RemediationRiskLevel(risk["level"])
        risk_score = float(risk["score"])
        by_sequence = {item["sequence"]: item for item in risk["actions"]}
        for action in actions:
            item = by_sequence.get(action["sequence"], {})
            action["risk_level"] = item.get("level", risk_level.value)
            action["risk_score"] = item.get("score", risk_score)
            action["risk_explanation"] = {
                "score": item.get("score", risk_score),
                "level": item.get("level", risk_level.value),
                "factors": item.get("factors", []),
            }
        decision = evaluate_policy(
            db,
            actions=actions,
            risk_level=risk_level,
            risk_score=risk_score,
            incident_id=incident.id,
            requester_role=canonical_role(actor) or actor.role,
            now=now,
        )
    else:
        risk = {
            "score": 0.0,
            "level": RemediationRiskLevel.low.value,
            "plan_factors": [],
            "actions": [],
            "summary": "No safe remediation action could be derived from the available evidence.",
        }
        risk_level = RemediationRiskLevel.low
        risk_score = 0.0
        decision = _policy_decision_deny_no_actions(now)

    if decision["decision"] == RemediationPolicyDecision.deny.value or not actions:
        status = RemediationPlanStatus.blocked
    elif decision["decision"] == RemediationPolicyDecision.require_approval.value:
        status = RemediationPlanStatus.pending_approval
    else:
        status = RemediationPlanStatus.approved

    policy_id = uuid.UUID(decision["policy_id"]) if decision.get("policy_id") else None
    policy = db.get(RemediationPolicy, policy_id) if policy_id else None
    expiration_minutes = int(policy.action_expiration_minutes) if policy else 60
    expires_at = now + timedelta(minutes=expiration_minutes)

    content = build_plan_content(
        db,
        context,
        actions,
        source=source_enum,
        ai_proposal=ai_record,
        policy_decision=decision,
        risk_explanation=risk,
        ai_title=(ai_plan or {}).get("title", ""),
        ai_summary=(ai_plan or {}).get("summary", ""),
        ai_preconditions=(ai_plan or {}).get("preconditions", []),
        ai_verification=(ai_plan or {}).get("verification_steps", []),
        ai_rollback=(ai_plan or {}).get("rollback_notes", ""),
    )
    fingerprint = incident_fingerprint(db, incident)

    plan = RemediationPlan(
        incident_id=incident.id,
        investigation_id=context.investigation_id,
        policy_id=policy_id,
        idempotency_key=idempotency_key,
        title=content["title"],
        summary=content["summary"],
        root_cause_hypothesis=content["root_cause_hypothesis"],
        hypothesis_category=content["hypothesis_category"],
        hypothesis_confidence=content["hypothesis_confidence"],
        source=source_enum,
        status=status,
        risk_level=risk_level,
        risk_score=risk_score,
        risk_explanation=risk,
        diagnosis_confidence=content["diagnosis_confidence"],
        target_resources=content["target_resources"],
        preconditions=content["preconditions"],
        expected_outcomes=content["expected_outcomes"],
        required_permissions=content["required_permissions"],
        dependencies=content["dependencies"],
        rollback_strategy=content["rollback_strategy"],
        verification_strategy=content["verification_strategy"],
        evidence_refs=content["evidence_refs"],
        policy_decision=decision,
        validation_errors=validation_errors,
        context_fingerprint=fingerprint,
        incident_status_at_plan=incident.status.value,
        expires_at=expires_at,
        ai_proposal=ai_record,
        created_by=actor.id,
        approved_by=None,
        approved_at=now if status == RemediationPlanStatus.approved else None,
        decision_note=(
            f"Auto-approved by policy '{decision.get('policy_name')}' (risk {risk_level.value}, approval not required)."
            if status == RemediationPlanStatus.approved
            else None
        ),
    )
    db.add(plan)
    db.flush()

    for action in actions:
        db.add(
            RemediationAction(
                plan_id=plan.id,
                sequence=action["sequence"],
                action_type=RemediationActionType(action["action_type"]),
                target_kind=action["target_kind"],
                target_id=action["target_id"],
                target_name=action["target_name"],
                target_environment=action["target_environment"],
                target_tier=action["target_tier"],
                parameters=action["parameters"],
                description=action["description"],
                rationale=action["rationale"],
                reversible=action["reversible"],
                data_loss_potential=action["data_loss_potential"],
                availability_impact=action["availability_impact"],
                maintenance_required=action["maintenance_required"],
                estimated_duration_seconds=action["estimated_duration_seconds"],
                required_permissions=action["required_permissions"],
                dependencies=[
                    dep
                    for dep in content["dependencies"]
                    if dep.get("sequence") == action["sequence"]
                ],
                risk_level=RemediationRiskLevel(action["risk_level"]),
                risk_score=action["risk_score"],
                risk_explanation=action["risk_explanation"],
                validation_status="valid",
                validation_errors=[],
                status=RemediationActionStatus.proposed,
            )
        )
    db.flush()
    if status == RemediationPlanStatus.approved:
        plan.approved_digest = plan_digest(plan, actions)

    created_audit = _audit(
        db,
        actor,
        "plan.created",
        "remediation_plan",
        plan.id,
        plan=plan,
        details={
            "reference": plan.reference,
            "source": source_enum.value,
            "status": status.value,
            "risk_level": risk_level.value,
            "risk_score": risk_score,
            "policy_decision": decision["decision"],
            "policy_name": decision.get("policy_name"),
            "policy_reasons": [r["message"] for r in decision.get("reasons", [])],
            "actions": [
                {
                    "sequence": a["sequence"],
                    "action_type": a["action_type"],
                    "target_name": a["target_name"],
                    "parameters": a["parameters"],
                }
                for a in actions
            ],
            "ai_proposal_status": ai_record.get("status") if ai_record else None,
            "validation_errors": validation_errors,
        },
    )
    _audit(
        db,
        actor,
        "policy.evaluated",
        "remediation_plan",
        plan.id,
        plan=plan,
        details={
            "decision": decision["decision"],
            "policy_name": decision.get("policy_name"),
            "reasons": [r["message"] for r in decision.get("reasons", [])],
            "checks": len(decision.get("checks", [])),
        },
    )

    if status == RemediationPlanStatus.pending_approval:
        db.add(
            RemediationApproval(
                plan_id=plan.id,
                status=RemediationApprovalStatus.pending,
                requested_by=actor.id,
                requested_by_email=actor.email,
                requested_at=now,
                expires_at=expires_at,
                requested_action={
                    "reference": plan.reference,
                    "title": plan.title,
                    "source": source_enum.value,
                    "risk_level": risk_level.value,
                    "risk_score": risk_score,
                    "actions": [
                        {
                            "sequence": a["sequence"],
                            "action_type": a["action_type"],
                            "target_kind": a["target_kind"],
                            "target_id": a["target_id"],
                            "target_name": a["target_name"],
                            "parameters": a["parameters"],
                            "reversible": a["reversible"],
                            "data_loss_potential": a["data_loss_potential"],
                            "risk_level": a["risk_level"],
                            "risk_score": a["risk_score"],
                        }
                        for a in actions
                    ],
                    "target_resources": content["target_resources"],
                    "required_permissions": content["required_permissions"],
                    "policy_reasons": [r["message"] for r in decision.get("reasons", [])],
                },
                risk_explanation={
                    "summary": risk.get("summary"),
                    "score": risk_score,
                    "level": risk_level.value,
                    "actions": risk.get("actions", []),
                    "plan_factors": risk.get("plan_factors", []),
                },
                expected_impact={
                    "outcomes": content["expected_outcomes"],
                    "targets": content["target_resources"],
                },
                rollback_plan=content["rollback_strategy"],
                audit_ref=str(created_audit.id),
            )
        )

    # Supersede earlier active plans for the same incident.
    prior_plans = list(
        db.scalars(
            _plan_query().where(
                RemediationPlan.incident_id == incident.id,
                RemediationPlan.id != plan.id,
                RemediationPlan.status.in_(PLAN_ACTIVE_STATUSES),
            )
        )
    )
    for prior in prior_plans:
        prior.status = RemediationPlanStatus.superseded
        if prior.approval is not None and prior.approval.status in (
            RemediationApprovalStatus.pending,
            RemediationApprovalStatus.approved,
        ):
            prior.approval.status = RemediationApprovalStatus.superseded
        _audit(
            db,
            actor,
            "plan.superseded",
            "remediation_plan",
            prior.id,
            plan=prior,
            details={"superseded_by": plan.reference},
        )
        _incident_event(
            db,
            incident.id,
            IncidentEventType.remediation_planned,
            f"Remediation plan {prior.reference} superseded by {plan.reference}.",
            actor=actor,
            metadata={"plan_id": str(prior.id), "superseded_by": str(plan.id)},
        )

    _incident_event(
        db,
        incident.id,
        IncidentEventType.remediation_planned,
        f"Remediation plan {plan.reference} generated ({source_enum.value}, risk {risk_level.value}, status {status.value}).",
        actor=actor,
        metadata={"plan_id": str(plan.id), "status": status.value, "risk_level": risk_level.value},
    )
    db.commit()
    return load_plan(db, plan.id)


def _stored_actions(plan: RemediationPlan) -> list[dict[str, Any]]:
    return [
        {
            "sequence": a.sequence,
            "action_type": a.action_type.value,
            "target_kind": a.target_kind,
            "target_id": a.target_id,
            "target_name": a.target_name,
            "target_environment": a.target_environment,
            "target_tier": a.target_tier,
            "parameters": a.parameters,
            "reversible": a.reversible,
            "data_loss_potential": a.data_loss_potential,
            "availability_impact": a.availability_impact,
            "maintenance_required": a.maintenance_required,
        }
        for a in sorted(plan.actions, key=lambda a: a.sequence)
    ]


def _handle_expiry(db: Session, plan: RemediationPlan, actor: User, now: datetime) -> None:
    if plan.expires_at is not None and plan.expires_at <= now:
        plan.status = RemediationPlanStatus.expired
        if plan.approval is not None and plan.approval.status == RemediationApprovalStatus.pending:
            plan.approval.status = RemediationApprovalStatus.expired
        _audit(
            db,
            actor,
            "plan.expired",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={"expired_at": plan.expires_at.isoformat(), "reference": plan.reference},
        )
        db.commit()
        raise ConflictError(f"Remediation plan {plan.reference} has expired and must be regenerated.")


def _handle_staleness(db: Session, plan: RemediationPlan, actor: User) -> None:
    incident = db.get(Incident, plan.incident_id)
    if incident is None:
        return
    current = incident_fingerprint(db, incident)
    if current != plan.context_fingerprint:
        plan.status = RemediationPlanStatus.superseded
        if plan.approval is not None and plan.approval.status in (
            RemediationApprovalStatus.pending,
            RemediationApprovalStatus.approved,
        ):
            plan.approval.status = RemediationApprovalStatus.superseded
        _audit(
            db,
            actor,
            "plan.stale_rejected",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={
                "reference": plan.reference,
                "reason": "Incident context changed since the plan was generated.",
                "expected_fingerprint": plan.context_fingerprint,
                "actual_fingerprint": current,
            },
        )
        db.commit()
        raise ConflictError(
            f"Remediation plan {plan.reference} is stale: the incident context changed after the plan was generated. Generate a new plan."
        )


def _fresh_policy_for_plan(db: Session, plan: RemediationPlan, now: datetime) -> dict[str, Any]:
    return evaluate_policy(
        db,
        actions=_stored_actions(plan),
        risk_level=plan.risk_level,
        risk_score=plan.risk_score,
        incident_id=plan.incident_id,
        requester_role=None,
        now=now,
        exclude_plan_id=plan.id,
    )


def _check_approver_authorization(plan: RemediationPlan, actor: User, decision: dict[str, Any]) -> None:
    roles = set(decision.get("approver_roles") or [])
    stored_roles = set((plan.policy_decision or {}).get("approver_roles") or [])
    allowed = {spelling for value in (roles or stored_roles) for spelling in role_aliases(value)}
    if canonical_role(actor) not in allowed:
        raise ForbiddenError(
            f"Role '{actor.role}' is not authorized to decide remediation approvals under the active policy."
        )


def approve_plan(
    db: Session,
    plan_id: uuid.UUID,
    actor: User,
    *,
    note: str | None = None,
    idempotency_key: str | None = None,
) -> RemediationPlan:
    plan = load_plan(db, plan_id)
    approval = plan.approval
    now = _now()
    if approval is not None and idempotency_key and approval.decision_idempotency_key == idempotency_key:
        if approval.status == RemediationApprovalStatus.approved:
            return plan
        raise ConflictError("Idempotency key was already used for a different approval decision.")
    _check_approver_authorization(plan, actor, plan.policy_decision or {})
    if approval is None:
        raise ConflictError(f"Plan {plan.reference} has no pending approval.")
    if approval.status != RemediationApprovalStatus.pending or plan.status != RemediationPlanStatus.pending_approval:
        raise ConflictError(f"Plan {plan.reference} is not awaiting approval (status: {plan.status.value}).")
    _handle_expiry(db, plan, actor, now)
    _handle_staleness(db, plan, actor)
    fresh = _fresh_policy_for_plan(db, plan, now)
    _check_approver_authorization(plan, actor, fresh)
    if fresh["decision"] == RemediationPolicyDecision.deny.value:
        plan.status = RemediationPlanStatus.blocked
        approval.status = RemediationApprovalStatus.cancelled
        approval.decision_note = "Blocked by current policy."
        _audit(
            db,
            actor,
            "approval.blocked_by_policy",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={"reasons": [r["message"] for r in fresh.get("reasons", [])]},
        )
        db.commit()
        raise ConflictError(
            "Current policy denies this plan; it cannot be approved.",
            details={"reasons": [r["message"] for r in fresh.get("reasons", [])]},
        )
    if not fresh.get("allow_self_approval", False) and plan.created_by == actor.id:
        raise ForbiddenError("The requester cannot approve their own remediation plan under the active policy.")
    if not risk_at_least(plan.risk_level, RemediationRiskLevel.high) and plan.risk_level == RemediationRiskLevel.critical:
        raise ConflictError("Critical-risk plans always require human approval and cannot be bypassed.")

    approval.status = RemediationApprovalStatus.approved
    approval.approver_id = actor.id
    approval.approver_email = actor.email
    approval.decided_at = now
    approval.decision_note = note
    approval.decision_idempotency_key = idempotency_key
    plan.status = RemediationPlanStatus.approved
    plan.approved_by = actor.id
    plan.approved_at = now
    plan.approved_digest = plan_digest(plan)
    plan.decision_note = note
    _audit(
        db,
        actor,
        "approval.approved",
        "remediation_approval",
        approval.id,
        plan=plan,
        details={
            "reference": plan.reference,
            "note": note,
            "risk_level": plan.risk_level.value,
            "risk_score": plan.risk_score,
            "approver_role": actor.role,
        },
    )
    _incident_event(
        db,
        plan.incident_id,
        IncidentEventType.remediation_approved,
        f"Remediation plan {plan.reference} approved by {actor.full_name}.",
        actor=actor,
        metadata={"plan_id": str(plan.id)},
    )
    db.commit()
    return load_plan(db, plan.id)


def reject_plan(
    db: Session,
    plan_id: uuid.UUID,
    actor: User,
    *,
    note: str | None = None,
    idempotency_key: str | None = None,
) -> RemediationPlan:
    plan = load_plan(db, plan_id)
    approval = plan.approval
    now = _now()
    if approval is not None and idempotency_key and approval.decision_idempotency_key == idempotency_key:
        if approval.status == RemediationApprovalStatus.rejected:
            return plan
        raise ConflictError("Idempotency key was already used for a different approval decision.")
    _check_approver_authorization(plan, actor, plan.policy_decision or {})
    if approval is None:
        raise ConflictError(f"Plan {plan.reference} has no pending approval.")
    if approval.status != RemediationApprovalStatus.pending or plan.status != RemediationPlanStatus.pending_approval:
        raise ConflictError(f"Plan {plan.reference} is not awaiting approval (status: {plan.status.value}).")
    _handle_expiry(db, plan, actor, now)

    approval.status = RemediationApprovalStatus.rejected
    approval.approver_id = actor.id
    approval.approver_email = actor.email
    approval.decided_at = now
    approval.decision_note = note
    approval.decision_idempotency_key = idempotency_key
    plan.status = RemediationPlanStatus.rejected
    plan.rejected_by = actor.id
    plan.rejected_at = now
    plan.decision_note = note
    _audit(
        db,
        actor,
        "approval.rejected",
        "remediation_approval",
        approval.id,
        plan=plan,
        details={"reference": plan.reference, "note": note, "approver_role": actor.role},
    )
    _incident_event(
        db,
        plan.incident_id,
        IncidentEventType.remediation_rejected,
        f"Remediation plan {plan.reference} rejected by {actor.full_name}.",
        actor=actor,
        metadata={"plan_id": str(plan.id)},
    )
    db.commit()
    return load_plan(db, plan.id)


def cancel_plan(
    db: Session,
    plan_id: uuid.UUID,
    actor: User,
    *,
    note: str | None = None,
    idempotency_key: str | None = None,
) -> RemediationPlan:
    plan = load_plan(db, plan_id)
    if not has_permission(actor, Permission.REMEDIATION_PLAN):
        raise ForbiddenError("Only administrators and operators can cancel remediation plans.")
    if plan.status == RemediationPlanStatus.cancelled:
        return plan
    if plan.status not in PLAN_ACTIVE_STATUSES:
        raise ConflictError(f"Plan {plan.reference} cannot be cancelled (status: {plan.status.value}).")
    plan.status = RemediationPlanStatus.cancelled
    plan.decision_note = note
    if plan.approval is not None and plan.approval.status in (
        RemediationApprovalStatus.pending,
        RemediationApprovalStatus.approved,
    ):
        plan.approval.status = RemediationApprovalStatus.cancelled
        plan.approval.decided_at = _now()
        plan.approval.decision_note = note
    _audit(
        db,
        actor,
        "plan.cancelled",
        "remediation_plan",
        plan.id,
        plan=plan,
        details={"reference": plan.reference, "note": note},
    )
    _incident_event(
        db,
        plan.incident_id,
        IncidentEventType.remediation_cancelled,
        f"Remediation plan {plan.reference} cancelled by {actor.full_name}.",
        actor=actor,
        metadata={"plan_id": str(plan.id)},
    )
    db.commit()
    return load_plan(db, plan.id)


def execute_plan(
    db: Session,
    plan_id: uuid.UUID,
    actor: User,
    *,
    idempotency_key: str | None = None,
) -> RemediationPlan:
    plan = load_plan(db, plan_id)
    if not has_permission(actor, Permission.REMEDIATION_EXECUTE):
        raise ForbiddenError("Only administrators and operators can execute remediation plans.")
    if idempotency_key:
        existing = db.scalar(
            select(RemediationExecution).where(RemediationExecution.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if existing.plan_id != plan.id:
                raise ConflictError("Idempotency key was already used for a different execution.")
            return load_plan(db, plan.id)
    now = _now()
    if plan.status == RemediationPlanStatus.executing:
        raise ConflictError(f"Plan {plan.reference} is already executing.")
    if plan.status in (RemediationPlanStatus.executed, RemediationPlanStatus.failed):
        raise ConflictError(f"Plan {plan.reference} has already been executed (status: {plan.status.value}).")
    if plan.status != RemediationPlanStatus.approved:
        raise ConflictError(
            f"Plan {plan.reference} must be approved before execution (status: {plan.status.value})."
        )
    _handle_expiry(db, plan, actor, now)
    _handle_staleness(db, plan, actor)

    fresh = _fresh_policy_for_plan(db, plan, now)
    if fresh["decision"] == RemediationPolicyDecision.deny.value:
        plan.status = RemediationPlanStatus.blocked
        _audit(
            db,
            actor,
            "execution.blocked_by_policy",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={"reasons": [r["message"] for r in fresh.get("reasons", [])]},
        )
        db.commit()
        raise ConflictError(
            "Current policy denies execution of this plan.",
            details={"reasons": [r["message"] for r in fresh.get("reasons", [])]},
        )
    plan.status = RemediationPlanStatus.executing
    plan.executing_started_at = now
    _audit(
        db,
        actor,
        "execution.started",
        "remediation_plan",
        plan.id,
        plan=plan,
        details={
            "reference": plan.reference,
            "simulated": True,
            "idempotency_key_supplied": bool(idempotency_key),
        },
    )
    actions = sorted(plan.actions, key=lambda a: a.sequence)
    failed = False
    first_execution = True
    for action in actions:
        if failed:
            action.status = RemediationActionStatus.skipped
            continue
        adapter = adapter_module.get_adapter(action.action_type.value)
        started = _now()
        try:
            output = adapter.execute(
                {
                    "action_type": action.action_type.value,
                    "target_kind": action.target_kind,
                    "target_id": action.target_id,
                    "target_name": action.target_name,
                    "parameters": action.parameters,
                }
            )
            succeeded = isinstance(output, dict) and output.get("status") != "failed"
        except Exception as exc:  # noqa: BLE001 - adapter failure is recorded, never crashes the transaction
            output = {"adapter": getattr(adapter, "name", "unknown"), "status": "failed", "error": str(exc)}
            succeeded = False
        finished = _now()
        action.executed_at = finished
        action.status = RemediationActionStatus.executed if succeeded else RemediationActionStatus.failed
        action.result = output
        db.add(
            RemediationExecution(
                plan_id=plan.id,
                action_id=action.id,
                adapter=getattr(adapter, "name", "simulated"),
                simulated=True,
                status=RemediationExecutionStatus.succeeded if succeeded else RemediationExecutionStatus.failed,
                idempotency_key=idempotency_key if first_execution else None,
                output=output,
                error_message=None if succeeded else str(output.get("error") or output.get("message") or "Action failed"),
                started_at=started,
                finished_at=finished,
                executed_by=actor.id,
            )
        )
        first_execution = False
        if not succeeded:
            failed = True
            _audit(
                db,
                actor,
                "execution.action_failed",
                "remediation_action",
                action.id,
                plan=plan,
                details={
                    "sequence": action.sequence,
                    "action_type": action.action_type.value,
                    "target_name": action.target_name,
                    "error": output.get("error") or output.get("message"),
                },
            )

    if failed:
        plan.status = RemediationPlanStatus.failed
        plan.executed_at = _now()
        _audit(
            db,
            actor,
            "execution.failed",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={"reference": plan.reference, "simulated": True},
        )
        _incident_event(
            db,
            plan.incident_id,
            IncidentEventType.remediation_executed,
            f"Remediation plan {plan.reference} execution failed (simulated adapter); remaining actions were skipped.",
            actor=actor,
            metadata={"plan_id": str(plan.id), "status": "failed"},
        )
    else:
        plan.status = RemediationPlanStatus.executed
        plan.executed_at = _now()
        _audit(
            db,
            actor,
            "execution.succeeded",
            "remediation_plan",
            plan.id,
            plan=plan,
            details={
                "reference": plan.reference,
                "simulated": True,
                "actions": [a.action_type.value for a in actions],
            },
        )
        _incident_event(
            db,
            plan.incident_id,
            IncidentEventType.remediation_executed,
            f"Remediation plan {plan.reference} executed successfully (simulated adapter, {len(actions)} action(s)).",
            actor=actor,
            metadata={"plan_id": str(plan.id), "status": "executed"},
        )
    db.commit()
    return load_plan(db, plan.id)


# ---- policies ---------------------------------------------------------------


def list_policies(db: Session) -> list[RemediationPolicy]:
    ensure_default_policy(db)
    db.commit()
    return list(
        db.scalars(select(RemediationPolicy).order_by(RemediationPolicy.priority.asc(), RemediationPolicy.name.asc()))
    )


def create_policy(db: Session, payload: dict[str, Any], actor: User) -> RemediationPolicy:
    if not has_permission(actor, Permission.REMEDIATION_POLICY_MANAGE):
        raise ForbiddenError("Only administrators can manage remediation policies.")
    errors = validate_policy_payload(payload)
    if errors:
        raise BadRequestError("Invalid remediation policy.", details={"fields": errors})
    name = str(payload.get("name") or "").strip()
    if not name:
        raise BadRequestError("Policy name is required.")
    if db.scalar(select(RemediationPolicy).where(RemediationPolicy.name == name)) is not None:
        raise ConflictError(f"A remediation policy named '{name}' already exists.")
    defaults = default_policy_values()
    defaults["name"] = name
    defaults["is_default"] = False
    values = {**defaults, **{k: v for k, v in payload.items() if v is not None}}
    policy = RemediationPolicy(
        **{
            **values,
            "created_by": actor.id,
            "updated_by": actor.id,
        }
    )
    db.add(policy)
    db.flush()
    _audit(
        db,
        actor,
        "policy.created",
        "remediation_policy",
        policy.id,
        details={"name": policy.name, "priority": policy.priority, "enabled": policy.enabled},
    )
    db.commit()
    db.refresh(policy)
    return policy


def update_policy(
    db: Session, policy_id: uuid.UUID, payload: dict[str, Any], actor: User
) -> RemediationPolicy:
    if not has_permission(actor, Permission.REMEDIATION_POLICY_MANAGE):
        raise ForbiddenError("Only administrators can manage remediation policies.")
    policy = db.get(RemediationPolicy, policy_id)
    if policy is None:
        raise NotFoundError("Remediation policy not found")
    errors = validate_policy_payload(payload)
    if errors:
        raise BadRequestError("Invalid remediation policy.", details={"fields": errors})
    if "name" in payload:
        name = str(payload["name"]).strip()
        if not name:
            raise BadRequestError("Policy name is required.")
        duplicate = db.scalar(
            select(RemediationPolicy).where(RemediationPolicy.name == name, RemediationPolicy.id != policy.id)
        )
        if duplicate is not None:
            raise ConflictError(f"A remediation policy named '{name}' already exists.")
    changed = []
    for key, value in payload.items():
        if value is None or not hasattr(policy, key) or key in ("id", "created_by", "updated_by"):
            continue
        if getattr(policy, key) != value:
            setattr(policy, key, value)
            changed.append(key)
    policy.updated_by = actor.id
    _audit(
        db,
        actor,
        "policy.updated",
        "remediation_policy",
        policy.id,
        details={"name": policy.name, "changed_fields": changed},
    )
    db.commit()
    db.refresh(policy)
    return policy


# ---- config snapshots and approved changes ----------------------------------


def register_config_snapshot(db: Session, service_id: uuid.UUID, payload: dict[str, Any], actor: User) -> ServiceConfigSnapshot:
    if not has_permission(actor, Permission.REMEDIATION_PLAN):
        raise ForbiddenError("Only administrators can register configuration snapshots.")
    service = db.get(Service, service_id)
    if service is None:
        raise NotFoundError("Service not found.")
    label = str(payload.get("version_label") or "").strip()
    if not label or len(label) > 64:
        raise BadRequestError("version_label is required (max 64 characters).")
    content = payload.get("content") or {}
    if not isinstance(content, dict):
        raise BadRequestError("content must be a JSON object.")
    duplicate = db.scalar(
        select(ServiceConfigSnapshot).where(
            ServiceConfigSnapshot.service_id == service_id,
            ServiceConfigSnapshot.version_label == label,
        )
    )
    if duplicate is not None:
        raise ConflictError("A snapshot with this version_label already exists for the service.")
    import hashlib
    import json

    checksum = hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()
    snapshot = ServiceConfigSnapshot(
        service_id=service_id,
        version_label=label,
        checksum=checksum,
        content=content,
        is_known_good=bool(payload.get("is_known_good", True)),
        created_by=actor.id,
    )
    db.add(snapshot)
    db.flush()
    _audit(
        db,
        actor,
        "config_snapshot.registered",
        "config_snapshot",
        snapshot.id,
        incident_id=None,
        details={"service_id": str(service_id), "version_label": label, "checksum": checksum},
    )
    db.commit()
    db.refresh(snapshot)
    return snapshot


def register_config_change(db: Session, service_id: uuid.UUID, payload: dict[str, Any], actor: User) -> ApprovedConfigChange:
    if not has_permission(actor, Permission.REMEDIATION_PLAN):
        raise ForbiddenError("Only administrators can register configuration changes.")
    service = db.get(Service, service_id)
    if service is None:
        raise NotFoundError("Service not found.")
    change_key = str(payload.get("change_key") or "").strip()
    if not change_key or len(change_key) > 64:
        raise BadRequestError("change_key is required (max 64 characters).")
    patch = payload.get("patch") or {}
    if not isinstance(patch, dict):
        raise BadRequestError("patch must be a JSON object.")
    duplicate = db.scalar(
        select(ApprovedConfigChange).where(
            ApprovedConfigChange.service_id == service_id,
            ApprovedConfigChange.change_key == change_key,
        )
    )
    if duplicate is not None:
        raise ConflictError("A change with this change_key already exists for the service.")
    approved = bool(payload.get("approved", False))
    change = ApprovedConfigChange(
        service_id=service_id,
        change_key=change_key,
        description=str(payload.get("description") or "")[:500],
        patch=patch,
        approved=approved,
        approved_by=actor.id if approved else None,
        approved_at=_now() if approved else None,
        created_by=actor.id,
    )
    db.add(change)
    db.flush()
    _audit(
        db,
        actor,
        "config_change.registered",
        "config_change",
        change.id,
        incident_id=None,
        details={"service_id": str(service_id), "change_key": change_key, "approved": approved},
    )
    db.commit()
    db.refresh(change)
    return change


def list_config_snapshots(db: Session, service_id: uuid.UUID) -> list[ServiceConfigSnapshot]:
    return list(
        db.scalars(
            select(ServiceConfigSnapshot)
            .where(ServiceConfigSnapshot.service_id == service_id)
            .order_by(ServiceConfigSnapshot.created_at.desc())
        )
    )


def list_config_changes(db: Session, service_id: uuid.UUID) -> list[ApprovedConfigChange]:
    return list(
        db.scalars(
            select(ApprovedConfigChange)
            .where(ApprovedConfigChange.service_id == service_id)
            .order_by(ApprovedConfigChange.created_at.desc())
        )
    )


def list_plans(
    db: Session,
    *,
    incident_id: uuid.UUID | None = None,
    status: str | None = None,
    risk_level: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[RemediationPlan], int]:
    from sqlalchemy import func

    query = _plan_query()
    count_query = select(func.count()).select_from(RemediationPlan)
    filters = []
    if incident_id is not None:
        filters.append(RemediationPlan.incident_id == incident_id)
    if status:
        filters.append(RemediationPlan.status == RemediationPlanStatus(status))
    if risk_level:
        filters.append(RemediationPlan.risk_level == RemediationRiskLevel(risk_level))
    for f in filters:
        query = query.where(f)
        count_query = count_query.where(f)
    total = int(db.scalar(count_query) or 0)
    plans = list(
        db.scalars(query.order_by(RemediationPlan.created_at.desc()).limit(limit).offset(offset))
    )
    return plans, total


def plan_audit(db: Session, plan_id: uuid.UUID) -> list[RemediationAuditLog]:
    return list(
        db.scalars(
            select(RemediationAuditLog)
            .where(RemediationAuditLog.plan_id == plan_id)
            .order_by(RemediationAuditLog.created_at.desc())
        )
    )


def list_audit(
    db: Session,
    *,
    actor: User,
    plan_id: uuid.UUID | None = None,
    incident_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[RemediationAuditLog], int]:
    from sqlalchemy import func

    if not has_permission(actor, Permission.SECURITY_READ):
        raise ForbiddenError("Only administrators and security auditors can view the global remediation audit log.")
    query = select(RemediationAuditLog)
    count_query = select(func.count()).select_from(RemediationAuditLog)
    if plan_id is not None:
        query = query.where(RemediationAuditLog.plan_id == plan_id)
        count_query = count_query.where(RemediationAuditLog.plan_id == plan_id)
    if incident_id is not None:
        query = query.where(RemediationAuditLog.incident_id == incident_id)
        count_query = count_query.where(RemediationAuditLog.incident_id == incident_id)
    total = int(db.scalar(count_query) or 0)
    items = list(
        db.scalars(query.order_by(RemediationAuditLog.created_at.desc()).limit(limit).offset(offset))
    )
    return items, total
