"""Post-incident reviews (blameless postmortems), approval workflow and action items (M15)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.command.content import generate_postmortem_draft
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models.command import IncidentPostmortem, PostmortemActionItem
from app.models.enums import (
    ActionItemPriority,
    ActionItemStatus,
    PostmortemStatus,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
)
from app.models.incident import Incident
from app.models.user import User
from app.security.permissions import Permission
from app.services.command_common import (
    actor_permission,
    append_timeline,
    assert_responder,
    display_name,
    enum_value,
    get_incident,
    record_audit,
    utcnow,
)
from app.services.command_serializers import action_item_to_dict, postmortem_to_dict

EDITABLE_FIELDS = (
    "title",
    "summary",
    "impact",
    "root_cause",
    "contributing_factors",
    "detection_notes",
    "timeline_highlights",
    "what_went_well",
    "what_to_improve",
    "severity",
    "blameless",
    "review_notes",
)
LIST_FIELDS = (
    "contributing_factors",
    "timeline_highlights",
    "what_went_well",
    "what_to_improve",
)


class CommandPostmortemService:
    def __init__(self, db: Session):
        self.db = db

    def get_or_none(self, incident: Incident) -> IncidentPostmortem | None:
        return self.db.scalar(
            select(IncidentPostmortem).where(IncidentPostmortem.incident_id == incident.id)
        )

    def get_for_incident(
        self, organization_id: uuid.UUID, incident_id: uuid.UUID
    ) -> IncidentPostmortem:
        incident = get_incident(self.db, organization_id, incident_id)
        postmortem = self.get_or_none(incident)
        if postmortem is None:
            raise NotFoundError("Post-incident review not found for this incident")
        return postmortem

    def get_by_id(self, organization_id: uuid.UUID, postmortem_id: uuid.UUID) -> IncidentPostmortem:
        postmortem = self.db.scalar(
            select(IncidentPostmortem).where(
                IncidentPostmortem.id == postmortem_id,
                IncidentPostmortem.organization_id == organization_id,
            )
        )
        if postmortem is None:
            raise NotFoundError("Post-incident review not found")
        return postmortem

    def serialize(self, postmortem: IncidentPostmortem | None) -> dict | None:
        if postmortem is None:
            return None
        return postmortem_to_dict(postmortem)

    def _require_manager(self, actor: User) -> None:
        if not actor_permission(actor, Permission.COMMAND_POSTMORTEM_MANAGE):
            raise ForbiddenError("Post-incident review management requires the command:postmortem_manage permission")

    def create(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentPostmortem, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        self._require_manager(actor)
        if idempotency_key:
            existing = self.get_or_none(incident)
            if existing is not None and existing.created_by == actor.id:
                return existing, False
        existing = self.get_or_none(incident)
        if existing is not None:
            raise ConflictError("A post-incident review already exists for this incident")

        generate = bool(payload.get("generate", True))
        draft = generate_postmortem_draft(self.db, incident) if generate else {}
        title = str(payload.get("title") or draft.get("title") or f"Post-incident review: {incident.title}")
        title = title.strip()
        if len(title) < 3:
            raise BadRequestError("Postmortem title must be at least 3 characters")

        def pick(field: str, default):
            if field in payload and payload[field] is not None:
                return payload[field]
            return draft.get(field, default)

        postmortem = IncidentPostmortem(
            organization_id=organization_id,
            incident_id=incident.id,
            status=PostmortemStatus.draft,
            title=title[:260],
            summary=str(pick("summary", "") or ""),
            impact=str(pick("impact", "") or ""),
            root_cause=str(pick("root_cause", "") or ""),
            contributing_factors=list(pick("contributing_factors", []) or []),
            detection_notes=str(pick("detection_notes", "") or ""),
            timeline_highlights=list(pick("timeline_highlights", []) or []),
            what_went_well=list(pick("what_went_well", []) or []),
            what_to_improve=list(pick("what_to_improve", []) or []),
            severity=str(pick("severity", enum_value(incident.severity)) or ""),
            blameless=bool(payload.get("blameless", True)),
            generated_draft=generate,
            source_snapshot=draft.get("source_snapshot", {}) if generate else {},
            created_by=actor.id,
            updated_by=actor.id,
            version=1,
            created_at=utcnow(),
        )
        self.db.add(postmortem)
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.postmortem,
            title="Post-incident review draft created",
            body=postmortem.title,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "postmortem_id": str(postmortem.id),
                "status": postmortem.status.value,
                "generated_draft": generate,
            },
            references=[{"type": "postmortem", "id": str(postmortem.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.created",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary="Post-incident review draft created",
            details={"generated_draft": generate},
        )
        return postmortem, True

    def update(
        self,
        organization_id: uuid.UUID,
        postmortem_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> IncidentPostmortem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_manager(actor)
        if postmortem.status in (PostmortemStatus.approved, PostmortemStatus.published):
            raise ConflictError(
                f"Post-incident review is {postmortem.status.value} and can no longer be edited"
            )
        changed: list[str] = []
        for field in EDITABLE_FIELDS:
            if field not in payload or payload[field] is None:
                continue
            value = payload[field]
            if field == "title":
                value = str(value).strip()
                if len(value) < 3:
                    raise BadRequestError("Postmortem title must be at least 3 characters")
                value = value[:260]
            elif field == "blameless":
                value = bool(value)
            elif field in LIST_FIELDS:
                if not isinstance(value, list):
                    raise BadRequestError(f"{field} must be a list")
            else:
                value = str(value)
            setattr(postmortem, field, value)
            changed.append(field)
        if not changed:
            raise BadRequestError("No editable fields were provided")
        postmortem.version = (postmortem.version or 1) + 1
        postmortem.updated_by = actor.id
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.updated",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary=f"Post-incident review updated (v{postmortem.version})",
            details={"fields": changed},
        )
        return postmortem

    def submit(
        self, organization_id: uuid.UUID, postmortem_id: uuid.UUID, actor: User
    ) -> IncidentPostmortem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_manager(actor)
        if postmortem.status != PostmortemStatus.draft:
            raise ConflictError(f"Post-incident review is {postmortem.status.value} and cannot be submitted")
        if not (postmortem.summary or "").strip():
            raise BadRequestError("A summary is required before submitting the review")
        if not (postmortem.root_cause or "").strip():
            raise BadRequestError("A root cause is required before submitting the review")
        postmortem.status = PostmortemStatus.in_review
        postmortem.submitted_by = actor.id
        postmortem.submitted_at = utcnow()
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.postmortem,
            title=f"Post-incident review submitted for approval by {display_name(actor)}",
            body=postmortem.title,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"postmortem_id": str(postmortem.id), "status": postmortem.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.submitted",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary="Post-incident review submitted for approval",
        )
        return postmortem

    def _require_reviewer(self, postmortem: IncidentPostmortem, actor: User) -> None:
        self._require_manager(actor)
        if postmortem.created_by is not None and postmortem.created_by == actor.id:
            raise ForbiddenError(
                "Separation of duties: the author of a post-incident review cannot approve or reject it"
            )

    def approve(
        self,
        organization_id: uuid.UUID,
        postmortem_id: uuid.UUID,
        actor: User,
        review_notes: str = "",
    ) -> IncidentPostmortem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_reviewer(postmortem, actor)
        if postmortem.status != PostmortemStatus.in_review:
            raise ConflictError(f"Post-incident review is {postmortem.status.value}, not in_review")
        postmortem.status = PostmortemStatus.approved
        postmortem.approved_by = actor.id
        postmortem.approved_by_name = display_name(actor)
        postmortem.approved_at = utcnow()
        if review_notes:
            postmortem.review_notes = review_notes
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.postmortem,
            title=f"Post-incident review approved by {display_name(actor)}",
            body=review_notes or postmortem.title,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"postmortem_id": str(postmortem.id), "status": postmortem.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.approved",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary="Post-incident review approved",
            details={"review_notes": review_notes or ""},
        )
        return postmortem

    def reject(
        self,
        organization_id: uuid.UUID,
        postmortem_id: uuid.UUID,
        actor: User,
        reason: str,
    ) -> IncidentPostmortem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_reviewer(postmortem, actor)
        if postmortem.status != PostmortemStatus.in_review:
            raise ConflictError(f"Post-incident review is {postmortem.status.value}, not in_review")
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BadRequestError("A rejection reason is required")
        postmortem.status = PostmortemStatus.draft
        postmortem.review_notes = reason
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.postmortem,
            title=f"Post-incident review returned for edits by {display_name(actor)}",
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"postmortem_id": str(postmortem.id), "status": postmortem.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.rejected",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary="Post-incident review returned for edits",
            details={"reason": reason},
        )
        return postmortem

    def publish(
        self, organization_id: uuid.UUID, postmortem_id: uuid.UUID, actor: User
    ) -> IncidentPostmortem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_manager(actor)
        if postmortem.status != PostmortemStatus.approved:
            raise ConflictError(
                f"Post-incident review must be approved before publishing (status: {postmortem.status.value})"
            )
        postmortem.status = PostmortemStatus.published
        postmortem.published_by = actor.id
        postmortem.published_at = utcnow()
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.postmortem,
            title=f"Post-incident review published by {display_name(actor)}",
            body=postmortem.title,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"postmortem_id": str(postmortem.id), "status": postmortem.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.published",
            incident_id=incident.id,
            entity_type="postmortem",
            entity_id=str(postmortem.id),
            summary="Post-incident review published",
        )
        return postmortem

    # ---------------------------------------------------------- action items

    def add_action_item(
        self,
        organization_id: uuid.UUID,
        postmortem_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> PostmortemActionItem:
        postmortem = self.get_by_id(organization_id, postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        self._require_manager(actor)
        title = str(payload.get("title") or "").strip()
        if len(title) < 3:
            raise BadRequestError("Action item title must be at least 3 characters")
        owner_id = payload.get("owner_id")
        owner_name = str(payload.get("owner_name") or "").strip()
        if owner_id is not None:
            owner = self.db.scalar(
                select(User).where(User.id == owner_id, User.organization_id == organization_id)
            )
            if owner is None:
                raise BadRequestError("Action item owner was not found")
            owner_name = display_name(owner)
        try:
            priority = ActionItemPriority(payload.get("priority") or ActionItemPriority.medium.value)
        except ValueError:
            raise BadRequestError("Invalid priority") from None
        item = PostmortemActionItem(
            organization_id=organization_id,
            postmortem_id=postmortem.id,
            title=title[:240],
            description=str(payload.get("description") or ""),
            owner_id=owner_id,
            owner_name=owner_name,
            due_date=payload.get("due_date"),
            priority=priority,
            status=ActionItemStatus.open,
            created_by=actor.id,
            created_at=utcnow(),
        )
        self.db.add(item)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.action_item_created",
            incident_id=incident.id,
            entity_type="action_item",
            entity_id=str(item.id),
            summary=f"Action item created: {item.title}",
            details={"postmortem_id": str(postmortem.id), "owner_name": item.owner_name},
        )
        return item

    def update_action_item(
        self,
        organization_id: uuid.UUID,
        item_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> PostmortemActionItem:
        item = self.db.scalar(
            select(PostmortemActionItem).where(
                PostmortemActionItem.id == item_id,
                PostmortemActionItem.organization_id == organization_id,
            )
        )
        if item is None:
            raise NotFoundError("Action item not found")
        postmortem = self.get_by_id(organization_id, item.postmortem_id)
        incident = get_incident(self.db, organization_id, postmortem.incident_id)
        assert_responder(self.db, incident, actor)
        if not actor_permission(actor, Permission.COMMAND_POSTMORTEM_MANAGE) and item.owner_id != actor.id:
            raise ForbiddenError(
                "Updating an action item requires command:postmortem_manage or being its owner"
            )
        changes: list[str] = []
        old_status = item.status
        if "title" in payload and payload["title"] is not None:
            title = str(payload["title"]).strip()
            if len(title) < 3:
                raise BadRequestError("Action item title must be at least 3 characters")
            item.title = title[:240]
            changes.append("title")
        if "description" in payload and payload["description"] is not None:
            item.description = str(payload["description"])
            changes.append("description")
        if "owner_id" in payload:
            if payload["owner_id"] is None:
                item.owner_id = None
                if payload.get("owner_name") is not None:
                    item.owner_name = str(payload["owner_name"]).strip()
                changes.append("owner")
            else:
                owner = self.db.scalar(
                    select(User).where(
                        User.id == payload["owner_id"], User.organization_id == organization_id
                    )
                )
                if owner is None:
                    raise BadRequestError("Action item owner was not found")
                item.owner_id = owner.id
                item.owner_name = display_name(owner)
                changes.append("owner")
        elif payload.get("owner_name") is not None:
            item.owner_name = str(payload["owner_name"]).strip()
            changes.append("owner")
        if "due_date" in payload:
            item.due_date = payload["due_date"]
            changes.append("due_date")
        if "priority" in payload and payload["priority"] is not None:
            try:
                item.priority = ActionItemPriority(payload["priority"])
            except ValueError:
                raise BadRequestError("Invalid priority") from None
            changes.append("priority")
        if "status" in payload and payload["status"] is not None:
            try:
                new_status = ActionItemStatus(payload["status"])
            except ValueError:
                raise BadRequestError("Invalid action item status") from None
            item.status = new_status
            item.completed_at = utcnow() if new_status == ActionItemStatus.completed else None
            changes.append("status")
        if not changes:
            raise BadRequestError("No updatable fields were provided")
        self.db.flush()
        if item.status != old_status:
            append_timeline(
                self.db,
                incident,
                event_type=TimelineEventType.postmortem,
                title=f"Action item {enum_value(item.status)}: {item.title}",
                body=f"Owner: {item.owner_name or 'unassigned'}",
                visibility=TimelineVisibility.responders,
                source=TimelineSource.human,
                actor=actor,
                metadata={
                    "postmortem_id": str(postmortem.id),
                    "action_item_id": str(item.id),
                    "status": enum_value(item.status),
                },
            )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="postmortem.action_item_updated",
            incident_id=incident.id,
            entity_type="action_item",
            entity_id=str(item.id),
            summary=f"Action item updated: {item.title}",
            details={"fields": changes, "status": enum_value(item.status)},
        )
        return item

    def list_action_items(
        self,
        organization_id: uuid.UUID,
        *,
        status: str | None = None,
        owner_id: uuid.UUID | None = None,
        overdue: bool | None = None,
    ) -> list[dict]:
        query = select(PostmortemActionItem).where(
            PostmortemActionItem.organization_id == organization_id
        )
        if status:
            try:
                query = query.where(PostmortemActionItem.status == ActionItemStatus(status))
            except ValueError:
                raise BadRequestError("Invalid action item status filter") from None
        if owner_id is not None:
            query = query.where(PostmortemActionItem.owner_id == owner_id)
        if overdue is True:
            query = query.where(
                PostmortemActionItem.due_date.is_not(None),
                PostmortemActionItem.due_date < utcnow().date(),
                PostmortemActionItem.status.in_([ActionItemStatus.open, ActionItemStatus.in_progress]),
            )
        rows = list(self.db.scalars(query.order_by(PostmortemActionItem.created_at.desc())))
        incident_refs = {}
        postmortems = {
            pm.id: pm
            for pm in self.db.scalars(
                select(IncidentPostmortem).where(
                    IncidentPostmortem.organization_id == organization_id
                )
            )
        }
        incident_ids = {pm.incident_id for pm in postmortems.values()}
        if incident_ids:
            for incident in self.db.scalars(
                select(Incident).where(Incident.id.in_(incident_ids))
            ):
                incident_refs[incident.id] = incident.reference
        items = []
        for row in rows:
            data = action_item_to_dict(row)
            pm = postmortems.get(row.postmortem_id)
            if pm is not None:
                data["incident_id"] = pm.incident_id
                data["incident_reference"] = incident_refs.get(pm.incident_id)
                data["postmortem_title"] = pm.title
            items.append(data)
        return items
