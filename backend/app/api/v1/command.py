"""Incident Command Center & operational collaboration API (Milestone 15)."""

from __future__ import annotations

import uuid
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Header, Query, Response, status

from app.api.deps import CurrentUser, DbSession
from app.models.enums import TimelineEventType, TimelineVisibility
from app.schemas.command import (
    ActionItemCreateRequest,
    ActionItemUpdateRequest,
    CommanderTakeoverRequest,
    CommanderTransferRequest,
    CommentCreateRequest,
    CommunicationApproveRequest,
    CommunicationCreateRequest,
    CommunicationRejectRequest,
    CommunicationSendRequest,
    CommunicationTemplateCreateRequest,
    CommunicationTemplateUpdateRequest,
    CommunicationUpdateRequest,
    DecisionCreateRequest,
    DecisionStatusRequest,
    DecisionSupersedeRequest,
    EscalationAcknowledgeRequest,
    EscalationAdvanceRequest,
    EscalationPolicyCreateRequest,
    EscalationPolicyUpdateRequest,
    EscalationResolveRequest,
    EscalationTickRequest,
    EscalationTriggerRequest,
    HandoverCreateRequest,
    HandoverRejectRequest,
    PostmortemApproveRequest,
    PostmortemCreateRequest,
    PostmortemRejectRequest,
    PostmortemUpdateRequest,
    RoleAssignRequest,
    RoleReleaseRequest,
    TimelineCorrectionRequest,
    TimelineCreateRequest,
    TimelinePinRequest,
)
from app.services.command_comms_service import CommandCommsService
from app.services.command_escalation_service import CommandEscalationService
from app.services.command_postmortem_service import CommandPostmortemService
from app.services.command_serializers import (
    action_item_to_dict,
    comment_to_dict,
    communication_to_dict,
    decision_to_dict,
    escalation_to_dict,
    handover_to_dict,
    policy_to_dict,
    postmortem_to_dict,
    template_to_dict,
    timeline_event_to_dict,
)
from app.services.command_service import CommandService, MANUAL_TIMELINE_TYPES

router = APIRouter(prefix="/command", tags=["command"])


def _timeline_types(values: list[TimelineEventType] | None) -> list[TimelineEventType] | None:
    return values or None


# ------------------------------------------------------------------ dashboard


@router.get("/overview", summary="Command center overview: active incidents, escalations, approvals and handovers")
def overview(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    return CommandService(db).overview(user.organization_id, user)


@router.get("/incidents/{incident_id}/workspace", summary="Full command workspace state for an incident")
def workspace(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    result = CommandService(db).workspace(user.organization_id, incident_id, user)
    db.commit()
    return result


# ------------------------------------------------------------------ timeline


@router.get("/incidents/{incident_id}/timeline/export", summary="Export the incident timeline as markdown or json")
def export_timeline(
    incident_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    format: str = Query(default="markdown", pattern="^(markdown|json)$"),
    audience: str = Query(default="internal", pattern="^(internal|stakeholders|public)$"),
) -> dict[str, Any]:
    result = CommandService(db).export_timeline(
        user.organization_id, incident_id, format=format, audience=audience
    )
    db.commit()
    return result


@router.get("/incidents/{incident_id}/timeline", summary="List the append-only incident timeline")
def list_timeline(
    incident_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    event_type: list[TimelineEventType] | None = Query(default=None),
    visibility: list[TimelineVisibility] | None = Query(default=None),
    pinned: bool | None = Query(default=None),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
) -> dict[str, Any]:
    result = CommandService(db).list_timeline(
        user.organization_id,
        incident_id,
        event_types=_timeline_types(event_type),
        visibilities=visibility,
        pinned=pinned,
        order=order,
        limit=limit,
        cursor=cursor,
    )
    db.commit()
    return result


@router.post(
    "/incidents/{incident_id}/timeline",
    status_code=status.HTTP_201_CREATED,
    summary="Append a timeline entry (idempotent with Idempotency-Key)",
)
def create_timeline_entry(
    incident_id: uuid.UUID,
    payload: TimelineCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row, created = CommandService(db).create_timeline_entry(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return timeline_event_to_dict(row)


@router.get(
    "/incidents/{incident_id}/timeline/{event_id}",
    summary="Get one timeline entry",
)
def get_timeline_entry(
    incident_id: uuid.UUID, event_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    row = CommandService(db).get_timeline_entry(user.organization_id, incident_id, event_id)
    return timeline_event_to_dict(row)


@router.post(
    "/incidents/{incident_id}/timeline/{event_id}/corrections",
    status_code=status.HTTP_201_CREATED,
    summary="Append a correction entry referencing the original timeline entry",
)
def correct_timeline_entry(
    incident_id: uuid.UUID,
    event_id: uuid.UUID,
    payload: TimelineCorrectionRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row, created = CommandService(db).create_timeline_entry(
        user.organization_id,
        incident_id,
        user,
        {"title": payload.title, "body": payload.body, "visibility": payload.visibility, "event_type": "note"},
        idempotency_key=idempotency_key,
        corrects_event_id=event_id,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return timeline_event_to_dict(row)


@router.post(
    "/incidents/{incident_id}/timeline/{event_id}/pin",
    summary="Pin or unpin a timeline entry (commander or deputy)",
)
def pin_timeline_entry(
    incident_id: uuid.UUID,
    event_id: uuid.UUID,
    payload: TimelinePinRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row = CommandService(db).pin_timeline_entry(
        user.organization_id, incident_id, event_id, user, payload.pinned
    )
    db.commit()
    return timeline_event_to_dict(row)


# --------------------------------------------------------------------- roles


@router.get("/incidents/{incident_id}/roles", summary="Active command roster, coverage and assignment history")
def list_roles(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    return CommandService(db).list_roles(user.organization_id, incident_id)


@router.post(
    "/incidents/{incident_id}/roles",
    status_code=status.HTTP_201_CREATED,
    summary="Assign a command role to a user",
)
def assign_role(
    incident_id: uuid.UUID,
    payload: RoleAssignRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row, created = CommandService(db).assign_role(
        user.organization_id, incident_id, user, payload.model_dump()
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return _assignment_dict(row)


def _assignment_dict(row) -> dict[str, Any]:
    from app.services.command_serializers import assignment_to_dict

    return assignment_to_dict(row)


@router.post(
    "/incidents/{incident_id}/roles/transfer-commander",
    status_code=status.HTTP_201_CREATED,
    summary="Transfer incident command to another user with a recorded reason",
)
def transfer_commander(
    incident_id: uuid.UUID,
    payload: CommanderTransferRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row = CommandService(db).transfer_commander(
        user.organization_id,
        incident_id,
        user,
        payload.to_user_id,
        payload.reason,
        payload.notes,
    )
    db.commit()
    return _assignment_dict(row)


@router.post(
    "/incidents/{incident_id}/roles/takeover",
    status_code=status.HTTP_201_CREATED,
    summary="Deputy commander takes over command with a recorded reason",
)
def takeover_commander(
    incident_id: uuid.UUID,
    payload: CommanderTakeoverRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row = CommandService(db).takeover_commander(
        user.organization_id, incident_id, user, payload.reason
    )
    db.commit()
    return _assignment_dict(row)


@router.post(
    "/incidents/{incident_id}/roles/{assignment_id}/release",
    summary="Release an active command role assignment",
)
def release_role(
    incident_id: uuid.UUID,
    assignment_id: uuid.UUID,
    payload: RoleReleaseRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row = CommandService(db).release_role(
        user.organization_id, incident_id, assignment_id, user, payload.reason
    )
    db.commit()
    return _assignment_dict(row)


# ------------------------------------------------------------------ comments


@router.get("/incidents/{incident_id}/comments", summary="List threaded comments and internal notes")
def list_comments(
    incident_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    include_internal: bool = Query(default=True),
) -> list[dict[str, Any]]:
    return CommandService(db).list_comments(
        user.organization_id, incident_id, include_internal=include_internal
    )


@router.post(
    "/incidents/{incident_id}/comments",
    status_code=status.HTTP_201_CREATED,
    summary="Add a comment or internal note (append-only)",
)
def create_comment(
    incident_id: uuid.UUID,
    payload: CommentCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row, created = CommandService(db).create_comment(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return comment_to_dict(row)


# --------------------------------------------------------------- escalations


@router.get("/escalation-policies", summary="List escalation policies")
def list_escalation_policies(db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return CommandEscalationService(db).list_policies(user.organization_id)


@router.post(
    "/escalation-policies",
    status_code=status.HTTP_201_CREATED,
    summary="Create an escalation policy with ordered levels and trigger conditions",
)
def create_escalation_policy(
    payload: EscalationPolicyCreateRequest, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    policy = CommandEscalationService(db).create_policy(
        user.organization_id, user, payload.model_dump()
    )
    db.commit()
    return policy_to_dict(policy)


@router.get("/escalation-policies/{policy_id}", summary="Get an escalation policy")
def get_escalation_policy(policy_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    policy = CommandEscalationService(db).get_policy(user.organization_id, policy_id)
    return policy_to_dict(policy)


@router.patch("/escalation-policies/{policy_id}", summary="Update an escalation policy")
def update_escalation_policy(
    policy_id: uuid.UUID,
    payload: EscalationPolicyUpdateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    policy = CommandEscalationService(db).update_policy(
        user.organization_id, policy_id, user, payload.model_dump(exclude_unset=True)
    )
    db.commit()
    return policy_to_dict(policy)


@router.delete(
    "/escalation-policies/{policy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an escalation policy that has never been used",
)
def delete_escalation_policy(policy_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Response:
    CommandEscalationService(db).delete_policy(user.organization_id, policy_id, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/escalations/tick",
    summary="Run the escalation tick: advance due levels, resolve closed incidents, evaluate auto rules",
)
def tick_escalations(
    db: DbSession,
    user: CurrentUser,
    payload: EscalationTickRequest | None = None,
) -> dict[str, Any]:
    now = payload.now if payload is not None else None
    if now is not None and now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    result = CommandEscalationService(db).tick(user.organization_id, now)
    db.commit()
    return result


@router.get("/incidents/{incident_id}/escalations", summary="List escalations for an incident")
def list_escalations(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return CommandEscalationService(db).list_escalations(user.organization_id, incident_id)


@router.post(
    "/incidents/{incident_id}/escalations/trigger",
    status_code=status.HTTP_201_CREATED,
    summary="Manually trigger an escalation policy on an incident",
)
def trigger_escalation(
    incident_id: uuid.UUID,
    payload: EscalationTriggerRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    service = CommandEscalationService(db)
    esc, created = service.trigger(
        user.organization_id,
        incident_id,
        user,
        payload.policy_id,
        payload.reason,
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    refreshed = service.get_escalation(user.organization_id, incident_id, esc.id)
    return service._serialize(refreshed)


@router.post(
    "/incidents/{incident_id}/escalations/evaluate",
    summary="Evaluate enabled escalation rules for one incident",
)
def evaluate_incident_escalations(
    incident_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    result = CommandEscalationService(db).evaluate_incident(
        user.organization_id, incident_id, user
    )
    db.commit()
    return result


@router.post(
    "/incidents/{incident_id}/escalations/{escalation_id}/acknowledge",
    summary="Acknowledge the current escalation level",
)
def acknowledge_escalation(
    incident_id: uuid.UUID,
    escalation_id: uuid.UUID,
    payload: EscalationAcknowledgeRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    service = CommandEscalationService(db)
    esc = service.acknowledge(
        user.organization_id, incident_id, escalation_id, user, payload.note
    )
    db.commit()
    return escalation_to_dict(esc, service._levels(esc.id))


@router.post(
    "/incidents/{incident_id}/escalations/{escalation_id}/advance",
    summary="Advance an escalation to the next level or exhaust it",
)
def advance_escalation(
    incident_id: uuid.UUID,
    escalation_id: uuid.UUID,
    payload: EscalationAdvanceRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    service = CommandEscalationService(db)
    esc = service.advance(user.organization_id, incident_id, escalation_id, user, payload.reason)
    db.commit()
    return escalation_to_dict(esc, service._levels(esc.id))


@router.post(
    "/incidents/{incident_id}/escalations/{escalation_id}/resolve",
    summary="Resolve an escalation",
)
def resolve_escalation(
    incident_id: uuid.UUID,
    escalation_id: uuid.UUID,
    payload: EscalationResolveRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    service = CommandEscalationService(db)
    esc = service.resolve(
        user.organization_id, incident_id, escalation_id, user, payload.reason
    )
    db.commit()
    return escalation_to_dict(esc, service._levels(esc.id))


@router.post(
    "/incidents/{incident_id}/escalations/{escalation_id}/cancel",
    summary="Cancel an escalation",
)
def cancel_escalation(
    incident_id: uuid.UUID,
    escalation_id: uuid.UUID,
    payload: EscalationResolveRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    service = CommandEscalationService(db)
    esc = service.resolve(
        user.organization_id, incident_id, escalation_id, user, payload.reason, cancelled=True
    )
    db.commit()
    return escalation_to_dict(esc, service._levels(esc.id))


# ----------------------------------------------------------- communications


@router.get("/comms/templates", summary="List communication templates (system defaults included)")
def list_communication_templates(db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    service = CommandCommsService(db)
    result = service.list_templates(user.organization_id)
    db.commit()
    return result


@router.post(
    "/comms/templates",
    status_code=status.HTTP_201_CREATED,
    summary="Create a communication template",
)
def create_communication_template(
    payload: CommunicationTemplateCreateRequest, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    template = CommandCommsService(db).create_template(
        user.organization_id, user, payload.model_dump()
    )
    db.commit()
    return template_to_dict(template)


@router.patch("/comms/templates/{template_id}", summary="Update a communication template")
def update_communication_template(
    template_id: uuid.UUID,
    payload: CommunicationTemplateUpdateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    template = CommandCommsService(db).update_template(
        user.organization_id, template_id, user, payload.model_dump(exclude_unset=True)
    )
    db.commit()
    return template_to_dict(template)


@router.delete(
    "/comms/templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a custom communication template",
)
def delete_communication_template(
    template_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> Response:
    CommandCommsService(db).delete_template(user.organization_id, template_id, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/incidents/{incident_id}/comms", summary="List communications for an incident")
def list_communications(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return CommandCommsService(db).list_for_incident(user.organization_id, incident_id)


@router.post(
    "/incidents/{incident_id}/comms",
    status_code=status.HTTP_201_CREATED,
    summary="Create a communication draft (optionally rendered from a template)",
)
def create_communication(
    incident_id: uuid.UUID,
    payload: CommunicationCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    comm, created = CommandCommsService(db).create_draft(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return communication_to_dict(comm)


@router.get("/comms/{comm_id}", summary="Get a communication")
def get_communication(comm_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    comm = CommandCommsService(db).get_communication(user.organization_id, comm_id)
    return communication_to_dict(comm)


@router.patch("/comms/{comm_id}", summary="Edit a communication draft")
def update_communication(
    comm_id: uuid.UUID,
    payload: CommunicationUpdateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    comm = CommandCommsService(db).update_draft(
        user.organization_id, comm_id, user, payload.model_dump(exclude_unset=True)
    )
    db.commit()
    return communication_to_dict(comm)


@router.post("/comms/{comm_id}/submit", summary="Submit a communication draft for approval")
def submit_communication(comm_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    comm = CommandCommsService(db).submit(user.organization_id, comm_id, user)
    db.commit()
    return communication_to_dict(comm)


@router.post("/comms/{comm_id}/approve", summary="Approve a communication (separate approver required)")
def approve_communication(
    comm_id: uuid.UUID,
    payload: CommunicationApproveRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    comm = CommandCommsService(db).approve(user.organization_id, comm_id, user, payload.note)
    db.commit()
    return communication_to_dict(comm)


@router.post("/comms/{comm_id}/reject", summary="Reject a communication with a reason")
def reject_communication(
    comm_id: uuid.UUID,
    payload: CommunicationRejectRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    comm = CommandCommsService(db).reject(user.organization_id, comm_id, user, payload.reason)
    db.commit()
    return communication_to_dict(comm)


@router.post(
    "/comms/{comm_id}/send",
    summary="Record delivery of an approved communication (no external provider is called)",
)
def send_communication(
    comm_id: uuid.UUID,
    payload: CommunicationSendRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    comm = CommandCommsService(db).send(
        user.organization_id,
        comm_id,
        user,
        confirm_external=payload.confirm_external,
        note=payload.note,
    )
    db.commit()
    return communication_to_dict(comm)


@router.post("/comms/{comm_id}/cancel", summary="Cancel a communication")
def cancel_communication(
    comm_id: uuid.UUID,
    payload: EscalationResolveRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    comm = CommandCommsService(db).cancel(user.organization_id, comm_id, user, payload.reason)
    db.commit()
    return communication_to_dict(comm)


# ----------------------------------------------------------------- decisions


@router.get("/incidents/{incident_id}/decisions", summary="List decisions for an incident")
def list_decisions(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    rows = CommandService(db).list_decisions(user.organization_id, incident_id)
    return [decision_to_dict(row) for row in rows]


@router.post(
    "/incidents/{incident_id}/decisions",
    status_code=status.HTTP_201_CREATED,
    summary="Record a proposed operational decision",
)
def create_decision(
    incident_id: uuid.UUID,
    payload: DecisionCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row, created = CommandService(db).create_decision(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return decision_to_dict(row)


@router.get("/decisions/{decision_id}", summary="Get a decision")
def get_decision(decision_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    return decision_to_dict(CommandService(db).get_decision(user.organization_id, decision_id))


@router.post("/decisions/{decision_id}/status", summary="Accept or reject a proposed decision")
def update_decision_status(
    decision_id: uuid.UUID,
    payload: DecisionStatusRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    from app.models.enums import DecisionStatus

    try:
        target = DecisionStatus(payload.status)
    except ValueError:
        from app.core.exceptions import BadRequestError

        raise BadRequestError("status must be accepted or rejected") from None
    row = CommandService(db).update_decision_status(
        user.organization_id, decision_id, user, target, payload.note
    )
    db.commit()
    return decision_to_dict(row)


@router.post(
    "/decisions/{decision_id}/supersede",
    status_code=status.HTTP_201_CREATED,
    summary="Supersede a decision with a new decision",
)
def supersede_decision(
    decision_id: uuid.UUID,
    payload: DecisionSupersedeRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    old, new = CommandService(db).supersede_decision(
        user.organization_id, decision_id, user, payload.model_dump()
    )
    db.commit()
    return {"superseded": decision_to_dict(old), "replacement": decision_to_dict(new)}


# ----------------------------------------------------------------- handovers


@router.get("/incidents/{incident_id}/handovers", summary="List handovers for an incident")
def list_handovers(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    rows = CommandService(db).list_handovers(user.organization_id, incident_id)
    return [handover_to_dict(row) for row in rows]


@router.post(
    "/incidents/{incident_id}/handovers",
    status_code=status.HTTP_201_CREATED,
    summary="Create a structured handover with an automatic incident snapshot",
)
def create_handover(
    incident_id: uuid.UUID,
    payload: HandoverCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row, created = CommandService(db).create_handover(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key or payload.idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return handover_to_dict(row)


@router.get("/handovers/{handover_id}", summary="Get a handover")
def get_handover(handover_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    return handover_to_dict(CommandService(db).get_handover(user.organization_id, handover_id))


@router.post("/handovers/{handover_id}/accept", summary="Accept a handover (recipient only)")
def accept_handover(handover_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    row = CommandService(db).accept_handover(user.organization_id, handover_id, user)
    db.commit()
    return handover_to_dict(row)


@router.post("/handovers/{handover_id}/reject", summary="Reject a handover with a reason (recipient only)")
def reject_handover(
    handover_id: uuid.UUID,
    payload: HandoverRejectRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    row = CommandService(db).reject_handover(
        user.organization_id, handover_id, user, payload.reason
    )
    db.commit()
    return handover_to_dict(row)


@router.post("/handovers/{handover_id}/cancel", summary="Cancel a pending handover")
def cancel_handover(handover_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    row = CommandService(db).cancel_handover(user.organization_id, handover_id, user)
    db.commit()
    return handover_to_dict(row)


# ---------------------------------------------------------------- postmortems


@router.get("/incidents/{incident_id}/postmortem", summary="Get the post-incident review for an incident")
def get_postmortem(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    pm = CommandPostmortemService(db).get_for_incident(user.organization_id, incident_id)
    return postmortem_to_dict(pm)


@router.post(
    "/incidents/{incident_id}/postmortem",
    status_code=status.HTTP_201_CREATED,
    summary="Create a post-incident review (deterministic draft generated from evidence by default)",
)
def create_postmortem(
    incident_id: uuid.UUID,
    payload: PostmortemCreateRequest,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    pm, created = CommandPostmortemService(db).create(
        user.organization_id,
        incident_id,
        user,
        payload.model_dump(),
        idempotency_key=idempotency_key,
    )
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return postmortem_to_dict(pm)


@router.get("/postmortems/{postmortem_id}", summary="Get a post-incident review by id")
def get_postmortem_by_id(postmortem_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    pm = CommandPostmortemService(db).get_by_id(user.organization_id, postmortem_id)
    return postmortem_to_dict(pm)


@router.patch("/postmortems/{postmortem_id}", summary="Edit a post-incident review draft or review")
def update_postmortem(
    postmortem_id: uuid.UUID,
    payload: PostmortemUpdateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    pm = CommandPostmortemService(db).update(
        user.organization_id, postmortem_id, user, payload.model_dump(exclude_unset=True)
    )
    db.commit()
    return postmortem_to_dict(pm)


@router.post("/postmortems/{postmortem_id}/submit", summary="Submit a post-incident review for approval")
def submit_postmortem(postmortem_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    pm = CommandPostmortemService(db).submit(user.organization_id, postmortem_id, user)
    db.commit()
    return postmortem_to_dict(pm)


@router.post("/postmortems/{postmortem_id}/approve", summary="Approve a post-incident review (different user required)")
def approve_postmortem(
    postmortem_id: uuid.UUID,
    payload: PostmortemApproveRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    pm = CommandPostmortemService(db).approve(
        user.organization_id, postmortem_id, user, payload.review_notes
    )
    db.commit()
    return postmortem_to_dict(pm)


@router.post("/postmortems/{postmortem_id}/reject", summary="Return a post-incident review for edits")
def reject_postmortem(
    postmortem_id: uuid.UUID,
    payload: PostmortemRejectRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    pm = CommandPostmortemService(db).reject(user.organization_id, postmortem_id, user, payload.reason)
    db.commit()
    return postmortem_to_dict(pm)


@router.post("/postmortems/{postmortem_id}/publish", summary="Publish an approved post-incident review")
def publish_postmortem(postmortem_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    pm = CommandPostmortemService(db).publish(user.organization_id, postmortem_id, user)
    db.commit()
    return postmortem_to_dict(pm)


@router.post(
    "/postmortems/{postmortem_id}/action-items",
    status_code=status.HTTP_201_CREATED,
    summary="Add a tracked follow-up action item to a post-incident review",
)
def add_action_item(
    postmortem_id: uuid.UUID,
    payload: ActionItemCreateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    item = CommandPostmortemService(db).add_action_item(
        user.organization_id, postmortem_id, user, payload.model_dump()
    )
    db.commit()
    return action_item_to_dict(item)


@router.get("/action-items", summary="List post-incident action items")
def list_action_items(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    owner_id: uuid.UUID | None = Query(default=None),
    overdue: bool | None = Query(default=None),
) -> list[dict[str, Any]]:
    return CommandPostmortemService(db).list_action_items(
        user.organization_id, status=status_filter, owner_id=owner_id, overdue=overdue
    )


@router.patch("/action-items/{item_id}", summary="Update a post-incident action item")
def update_action_item(
    item_id: uuid.UUID,
    payload: ActionItemUpdateRequest,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, Any]:
    item = CommandPostmortemService(db).update_action_item(
        user.organization_id, item_id, user, payload.model_dump(exclude_unset=True)
    )
    db.commit()
    return action_item_to_dict(item)


# --------------------------------------------------------------------- audit


@router.get("/audit", summary="Query the append-only command audit trail")
def list_audit(
    db: DbSession,
    user: CurrentUser,
    incident_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    actor_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return CommandService(db).list_audit(
        user.organization_id,
        incident_id=incident_id,
        action=action,
        actor_id=actor_id,
        limit=limit,
        offset=offset,
    )
