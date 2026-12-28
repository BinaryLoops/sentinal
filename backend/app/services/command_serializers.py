"""Serializers shared by command-center services (plain dicts for JSON responses)."""

from __future__ import annotations

from app.models.command import (
    CommunicationTemplate,
    EscalationPolicy,
    IncidentCommandAssignment,
    IncidentComment,
    IncidentCommunication,
    IncidentDecision,
    IncidentEscalation,
    IncidentEscalationLevel,
    IncidentHandover,
    IncidentPostmortem,
    PostmortemActionItem,
)
from app.services.command_common import as_utc, enum_value
from app.services.command_common import timeline_event_to_dict  # re-export


def assignment_to_dict(a: IncidentCommandAssignment) -> dict:
    return {
        "id": a.id,
        "incident_id": a.incident_id,
        "user_id": a.user_id,
        "user_name": a.user_name,
        "role": a.role,
        "status": a.status,
        "scope": a.scope,
        "notes": a.notes,
        "assignment_reason": a.assignment_reason,
        "assigned_by": a.assigned_by,
        "assigned_by_name": a.assigned_by_name,
        "assigned_at": as_utc(a.assigned_at),
        "ended_at": as_utc(a.ended_at),
        "ended_by": a.ended_by,
        "ended_by_name": a.ended_by_name,
        "ended_reason": a.ended_reason,
    }


def _level_to_dict(level: IncidentEscalationLevel) -> dict:
    return {
        "id": level.id,
        "escalation_id": level.escalation_id,
        "level": level.level,
        "target_role": level.target_role,
        "target_user_id": level.target_user_id,
        "target_user_name": level.target_user_name,
        "channel": level.channel,
        "status": level.status,
        "due_at": as_utc(level.due_at),
        "activated_at": as_utc(level.activated_at),
        "notified_at": as_utc(level.notified_at),
        "notification_status": level.notification_status,
        "notification_note": level.notification_note,
        "acknowledged_at": as_utc(level.acknowledged_at),
        "acknowledged_by": level.acknowledged_by,
        "acknowledged_by_name": level.acknowledged_by_name,
        "timed_out_at": as_utc(level.timed_out_at),
        "note": level.note,
    }


def escalation_to_dict(
    esc: IncidentEscalation, levels: list[IncidentEscalationLevel] | None = None
) -> dict:
    return {
        "id": esc.id,
        "incident_id": esc.incident_id,
        "policy_id": esc.policy_id,
        "policy_name": esc.policy_name,
        "status": esc.status,
        "trigger_type": esc.trigger_type,
        "trigger_reason": esc.trigger_reason,
        "triggered_by": esc.triggered_by,
        "triggered_by_name": esc.triggered_by_name,
        "current_level": esc.current_level,
        "next_due_at": as_utc(esc.next_due_at),
        "started_at": as_utc(esc.started_at),
        "acknowledged_at": as_utc(esc.acknowledged_at),
        "acknowledged_by": esc.acknowledged_by,
        "acknowledged_by_name": esc.acknowledged_by_name,
        "resolved_at": as_utc(esc.resolved_at),
        "resolved_by": esc.resolved_by,
        "resolved_by_name": esc.resolved_by_name,
        "resolve_reason": esc.resolve_reason,
        "exhausted_at": as_utc(esc.exhausted_at),
        "dedupe_key": esc.dedupe_key,
        "condition_snapshot": esc.condition_snapshot or {},
        "levels": [_level_to_dict(level) for level in (levels or [])],
        "created_at": as_utc(esc.created_at),
        "updated_at": as_utc(esc.updated_at),
    }


def policy_to_dict(policy: EscalationPolicy) -> dict:
    return {
        "id": policy.id,
        "name": policy.name,
        "description": policy.description,
        "enabled": policy.enabled,
        "priority": policy.priority,
        "match_mode": policy.match_mode,
        "conditions": policy.conditions or {},
        "levels": policy.levels or [],
        "created_by": policy.created_by,
        "updated_by": policy.updated_by,
        "created_at": as_utc(policy.created_at),
        "updated_at": as_utc(policy.updated_at),
    }


def template_to_dict(template: CommunicationTemplate) -> dict:
    return {
        "id": template.id,
        "code": template.code,
        "name": template.name,
        "description": template.description,
        "category": template.category,
        "channel": template.channel,
        "subject_template": template.subject_template,
        "body_template": template.body_template,
        "enabled": template.enabled,
        "is_system": template.is_system,
        "created_by": template.created_by,
        "updated_by": template.updated_by,
        "created_at": as_utc(template.created_at),
        "updated_at": as_utc(template.updated_at),
    }


def communication_to_dict(comm: IncidentCommunication) -> dict:
    return {
        "id": comm.id,
        "incident_id": comm.incident_id,
        "template_id": comm.template_id,
        "category": comm.category,
        "channel": comm.channel,
        "audience": comm.audience,
        "subject": comm.subject,
        "body": comm.body,
        "status": comm.status,
        "generated_from_template": comm.generated_from_template,
        "generation_context": comm.generation_context or {},
        "edit_history": comm.edit_history or [],
        "created_by": comm.created_by,
        "created_by_name": comm.created_by_name,
        "submitted_by": comm.submitted_by,
        "submitted_at": as_utc(comm.submitted_at),
        "approved_by": comm.approved_by,
        "approved_by_name": comm.approved_by_name,
        "approved_at": as_utc(comm.approved_at),
        "rejected_by": comm.rejected_by,
        "rejected_at": as_utc(comm.rejected_at),
        "rejection_reason": comm.rejection_reason,
        "sent_by": comm.sent_by,
        "sent_by_name": comm.sent_by_name,
        "sent_at": as_utc(comm.sent_at),
        "cancelled_by": comm.cancelled_by,
        "cancelled_at": as_utc(comm.cancelled_at),
        "delivery_status": comm.delivery_status,
        "delivery_note": comm.delivery_note,
        "idempotency_key": comm.idempotency_key,
        "created_at": as_utc(comm.created_at),
        "updated_at": as_utc(comm.updated_at),
    }


def decision_to_dict(decision: IncidentDecision) -> dict:
    return {
        "id": decision.id,
        "incident_id": decision.incident_id,
        "title": decision.title,
        "rationale": decision.rationale,
        "alternatives": decision.alternatives or [],
        "status": decision.status,
        "proposed_by": decision.proposed_by,
        "proposed_by_name": decision.proposed_by_name,
        "decided_by": decision.decided_by,
        "decided_by_name": decision.decided_by_name,
        "decided_at": as_utc(decision.decided_at),
        "participants": decision.participants or [],
        "evidence_refs": decision.evidence_refs or [],
        "impact": decision.impact,
        "review_at": as_utc(decision.review_at),
        "superseded_by_id": decision.superseded_by_id,
        "supersedes_id": decision.supersedes_id,
        "history": decision.history or [],
        "idempotency_key": decision.idempotency_key,
        "created_at": as_utc(decision.created_at),
        "updated_at": as_utc(decision.updated_at),
    }


def handover_to_dict(handover: IncidentHandover) -> dict:
    return {
        "id": handover.id,
        "incident_id": handover.incident_id,
        "from_user_id": handover.from_user_id,
        "from_user_name": handover.from_user_name,
        "to_user_id": handover.to_user_id,
        "to_user_name": handover.to_user_name,
        "status": handover.status,
        "shift_summary": handover.shift_summary,
        "current_status": handover.current_status,
        "outstanding_items": handover.outstanding_items or [],
        "pending_approvals": handover.pending_approvals or [],
        "active_remediation": handover.active_remediation or [],
        "next_actions": handover.next_actions or [],
        "risks": handover.risks or [],
        "snapshot": handover.snapshot or {},
        "notes": handover.notes,
        "created_by": handover.created_by,
        "responded_by": handover.responded_by,
        "responded_at": as_utc(handover.responded_at),
        "rejection_reason": handover.rejection_reason,
        "cancelled_at": as_utc(handover.cancelled_at),
        "idempotency_key": handover.idempotency_key,
        "created_at": as_utc(handover.created_at),
        "updated_at": as_utc(handover.updated_at),
    }


def action_item_to_dict(item: PostmortemActionItem) -> dict:
    return {
        "id": item.id,
        "postmortem_id": item.postmortem_id,
        "title": item.title,
        "description": item.description,
        "owner_id": item.owner_id,
        "owner_name": item.owner_name,
        "due_date": item.due_date,
        "priority": item.priority,
        "status": item.status,
        "created_by": item.created_by,
        "completed_at": as_utc(item.completed_at),
        "created_at": as_utc(item.created_at),
        "updated_at": as_utc(item.updated_at),
    }


def postmortem_to_dict(postmortem: IncidentPostmortem) -> dict:
    return {
        "id": postmortem.id,
        "incident_id": postmortem.incident_id,
        "status": postmortem.status,
        "title": postmortem.title,
        "summary": postmortem.summary,
        "impact": postmortem.impact,
        "root_cause": postmortem.root_cause,
        "contributing_factors": postmortem.contributing_factors or [],
        "detection_notes": postmortem.detection_notes,
        "timeline_highlights": postmortem.timeline_highlights or [],
        "what_went_well": postmortem.what_went_well or [],
        "what_to_improve": postmortem.what_to_improve or [],
        "severity": postmortem.severity,
        "blameless": postmortem.blameless,
        "generated_draft": postmortem.generated_draft,
        "source_snapshot": postmortem.source_snapshot or {},
        "created_by": postmortem.created_by,
        "updated_by": postmortem.updated_by,
        "submitted_by": postmortem.submitted_by,
        "submitted_at": as_utc(postmortem.submitted_at),
        "approved_by": postmortem.approved_by,
        "approved_by_name": postmortem.approved_by_name,
        "approved_at": as_utc(postmortem.approved_at),
        "published_by": postmortem.published_by,
        "published_at": as_utc(postmortem.published_at),
        "review_notes": postmortem.review_notes,
        "version": postmortem.version,
        "action_items": [action_item_to_dict(item) for item in postmortem.action_items],
        "created_at": as_utc(postmortem.created_at),
        "updated_at": as_utc(postmortem.updated_at),
    }


def comment_to_dict(comment: IncidentComment) -> dict:
    return {
        "id": comment.id,
        "incident_id": comment.incident_id,
        "parent_id": comment.parent_id,
        "author_id": comment.author_id,
        "author_name": comment.author_name,
        "author_type": comment.author_type,
        "body": comment.body,
        "is_internal_note": comment.is_internal_note,
        "visibility": comment.visibility,
        "idempotency_key": comment.idempotency_key,
        "created_at": as_utc(comment.created_at),
    }


def audit_to_dict(row) -> dict:
    return {
        "id": row.id,
        "seq": row.seq,
        "incident_id": row.incident_id,
        "actor_id": row.actor_id,
        "actor_name": row.actor_name,
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "summary": row.summary,
        "details": row.details or {},
        "created_at": as_utc(row.created_at),
    }


__all__ = [
    "action_item_to_dict",
    "assignment_to_dict",
    "audit_to_dict",
    "comment_to_dict",
    "communication_to_dict",
    "decision_to_dict",
    "enum_value",
    "escalation_to_dict",
    "handover_to_dict",
    "policy_to_dict",
    "postmortem_to_dict",
    "template_to_dict",
    "timeline_event_to_dict",
]
