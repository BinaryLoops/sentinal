"""Knowledge coverage-gap detection, prioritisation and review state."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.alert import Alert
from app.models.enums import (
    AlertSeverity,
    IncidentStatus,
    KnowledgeDocumentStatus,
    KnowledgeFeedbackKind,
    KnowledgeGapPriority,
    KnowledgeGapStatus,
    KnowledgeGapType,
    KnowledgeIngestionStatus,
    KnowledgeSourceType,
    ServiceEnvironment,
)
from app.models.incident import Incident
from app.models.intelligence import IncidentAlert
from app.models.knowledge import (
    KnowledgeDocument,
    KnowledgeDocumentService,
    KnowledgeDocumentVersion,
    KnowledgeFeedback,
    KnowledgeGap,
    KnowledgeQuery,
)
from app.models.service import Service

RUNBOOK_SOURCE_TYPES = {KnowledgeSourceType.runbook.value, KnowledgeSourceType.sop.value}
UNRESOLVED_STATUSES = [
    IncidentStatus.open.value,
    IncidentStatus.investigating.value,
    IncidentStatus.identified.value,
    IncidentStatus.monitoring.value,
]
HIGH_SEVERITIES = {AlertSeverity.critical.value, AlertSeverity.high.value}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _signature(evidence: dict) -> str:
    payload = json.dumps(evidence, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class GapDraft:
    gap_key: str
    gap_type: KnowledgeGapType
    title: str
    description: str
    priority: KnowledgeGapPriority
    service_id: uuid.UUID | None = None
    topic: str | None = None
    evidence: dict = field(default_factory=dict)


@dataclass
class GapScanSummary:
    detected: int = 0
    created: int = 0
    updated: int = 0
    reopened: int = 0
    unchanged: int = 0
    by_type: dict = field(default_factory=dict)
    by_priority: dict = field(default_factory=dict)
    scanned_at: str = ""


class KnowledgeGapService:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings or get_settings()

    # ------------------------------------------------------------------ coverage helpers
    def _covered_services(self) -> set[uuid.UUID]:
        rows = self.db.execute(
            select(KnowledgeDocumentService.service_id)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeDocumentService.document_id)
            .where(
                KnowledgeDocument.status == KnowledgeDocumentStatus.active.value,
                KnowledgeDocument.ingestion_status == KnowledgeIngestionStatus.ready.value,
                KnowledgeDocument.source_type.in_(RUNBOOK_SOURCE_TYPES),
            )
        ).all()
        return {row[0] for row in rows}

    # ------------------------------------------------------------------ detection
    def detect(self) -> list[GapDraft]:
        now = _utcnow()
        drafts: list[GapDraft] = []
        covered_services = self._covered_services()
        drafts.extend(self._detect_unresolved_incidents(now))
        drafts.extend(self._detect_recurring_uncovered(now, covered_services))
        drafts.extend(self._detect_missing_runbooks(covered_services))
        drafts.extend(self._detect_stale_documents(now))
        drafts.extend(self._detect_missing_knowledge(now))
        return drafts

    def _detect_unresolved_incidents(self, now: datetime) -> list[GapDraft]:
        cutoff = now - timedelta(days=30)
        incidents = self.db.scalars(
            select(Incident)
            .where(Incident.status.in_(UNRESOLVED_STATUSES), Incident.created_at >= cutoff)
            .order_by(Incident.created_at.desc())
            .limit(200)
        ).all()
        if not incidents:
            return []
        incident_ids = [incident.id for incident in incidents]
        covered_services = self._covered_services()
        matched = {
            row[0]
            for row in self.db.execute(
                select(KnowledgeQuery.incident_id)
                .where(KnowledgeQuery.incident_id.in_(incident_ids), KnowledgeQuery.result_count > 0)
                .distinct()
            ).all()
        }
        drafts: list[GapDraft] = []
        for incident in incidents:
            if incident.service_id in covered_services or incident.id in matched:
                continue
            severity = getattr(incident.severity, "value", str(incident.severity))
            priority = KnowledgeGapPriority.high if severity in HIGH_SEVERITIES else KnowledgeGapPriority.medium
            drafts.append(
                GapDraft(
                    gap_key=f"unresolved_incident:{incident.id}",
                    gap_type=KnowledgeGapType.unresolved_incident,
                    service_id=incident.service_id,
                    topic=incident.title[:300],
                    title=f"Unresolved incident #{incident.number} has no matching knowledge: {incident.title[:180]}",
                    description=(
                        "No active runbook/SOP is linked to the affected service and the investigation "
                        "retrieved no sufficient knowledge. Capture the resolution as a postmortem or runbook."
                    ),
                    priority=priority,
                    evidence={
                        "incident_id": str(incident.id),
                        "number": incident.number,
                        "title": incident.title,
                        "severity": severity,
                        "status": getattr(incident.status, "value", str(incident.status)),
                        "service_id": str(incident.service_id) if incident.service_id else None,
                        "created_at": incident.created_at.isoformat() if incident.created_at else None,
                    },
                )
            )
        return drafts

    def _detect_recurring_uncovered(self, now: datetime, covered_services: set[uuid.UUID]) -> list[GapDraft]:
        cutoff = now - timedelta(days=90)
        rows = self.db.execute(
            select(
                Incident.service_id,
                Alert.rule,
                func.count(func.distinct(Incident.id)),
                func.array_agg(Incident.id),
                func.max(Incident.severity),
            )
            .join(IncidentAlert, IncidentAlert.incident_id == Incident.id)
            .join(Alert, Alert.id == IncidentAlert.alert_id)
            .where(Incident.created_at >= cutoff, Incident.service_id.is_not(None))
            .group_by(Incident.service_id, Alert.rule)
            .having(func.count(func.distinct(Incident.id)) >= 2)
        ).all()
        drafts: list[GapDraft] = []
        for service_id, rule, count, incident_ids, max_severity in rows:
            if service_id in covered_services:
                continue
            service = self.db.get(Service, service_id)
            service_name = service.name if service is not None else "unknown service"
            rule_value = getattr(rule, "value", str(rule))
            rule_label = rule_value.replace("_", " ")
            severity_value = getattr(max_severity, "value", str(max_severity))
            priority = (
                KnowledgeGapPriority.high
                if count >= 3 or severity_value in HIGH_SEVERITIES
                else KnowledgeGapPriority.medium
            )
            unique_ids = sorted({str(item) for item in (incident_ids or [])})
            drafts.append(
                GapDraft(
                    gap_key=f"recurring_uncovered:{service_id}:{rule_value}",
                    gap_type=KnowledgeGapType.recurring_uncovered,
                    service_id=service_id,
                    topic=rule_label[:300],
                    title=f"Recurring '{rule_label}' incidents on {service_name} without a runbook",
                    description=(
                        f"{count} incidents in the last 90 days share the alert rule '{rule_label}' on "
                        f"{service_name}, and no active runbook or SOP is linked to the service."
                    ),
                    priority=priority,
                    evidence={
                        "count": int(count),
                        "rule": rule_value,
                        "incident_ids": unique_ids,
                        "max_severity": severity_value,
                        "window_days": 90,
                    },
                )
            )
        return drafts

    def _detect_missing_runbooks(self, covered_services: set[uuid.UUID]) -> list[GapDraft]:
        services = self.db.scalars(
            select(Service).where(Service.environment == ServiceEnvironment.production.value).order_by(Service.name)
        ).all()
        drafts: list[GapDraft] = []
        for service in services:
            if service.id in covered_services:
                continue
            drafts.append(
                GapDraft(
                    gap_key=f"missing_runbook:{service.id}",
                    gap_type=KnowledgeGapType.missing_runbook,
                    service_id=service.id,
                    topic=service.name[:300],
                    title=f"No runbook or SOP linked to production service {service.name}",
                    description=(
                        f"{service.name} runs in production without an active runbook or SOP in the knowledge base."
                    ),
                    priority=KnowledgeGapPriority.medium,
                    evidence={
                        "service_id": str(service.id),
                        "service_name": service.name,
                        "environment": getattr(service.environment, "value", str(service.environment)),
                        "tier": getattr(service.tier, "value", str(service.tier)),
                    },
                )
            )
        return drafts

    def _detect_stale_documents(self, now: datetime) -> list[GapDraft]:
        cutoff = now - timedelta(days=self.settings.knowledge_stale_days)
        documents = self.db.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.status != KnowledgeDocumentStatus.archived.value)
        ).all()
        if not documents:
            return []
        flagged_counts: dict[uuid.UUID, int] = {}
        for document_id, count in self.db.execute(
            select(KnowledgeFeedback.document_id, func.count())
            .where(
                KnowledgeFeedback.kind.in_([KnowledgeFeedbackKind.outdated.value, KnowledgeFeedbackKind.incorrect.value]),
                KnowledgeFeedback.document_id.is_not(None),
            )
            .group_by(KnowledgeFeedback.document_id)
        ).all():
            flagged_counts[document_id] = int(count)
        drafts: list[GapDraft] = []
        for document in documents:
            if document.ingestion_status != KnowledgeIngestionStatus.ready:
                continue
            reference = _aware(document.last_reviewed_at or document.created_at)
            stale = reference is not None and reference < cutoff
            flagged = document.status == KnowledgeDocumentStatus.needs_review or document.id in flagged_counts
            if not stale and not flagged:
                continue
            days = (now - reference).days if reference else None
            reasons: list[str] = []
            if stale:
                reasons.append(f"not reviewed for {days} days")
            if document.status == KnowledgeDocumentStatus.needs_review:
                reasons.append("marked needs_review")
            if document.id in flagged_counts:
                reasons.append(f"{flagged_counts[document.id]} outdated/incorrect feedback")
            drafts.append(
                GapDraft(
                    gap_key=f"stale_document:{document.id}:{document.current_version}",
                    gap_type=KnowledgeGapType.stale_document,
                    service_id=None,
                    topic=document.title[:300],
                    title=f"Document needs review: {document.title[:180]}",
                    description="Knowledge document review is due: " + "; ".join(reasons) + ".",
                    priority=(
                        KnowledgeGapPriority.high if document.id in flagged_counts else KnowledgeGapPriority.medium
                    ),
                    evidence={
                        "document_id": str(document.id),
                        "document_title": document.title,
                        "version": document.current_version,
                        "status": getattr(document.status, "value", str(document.status)),
                        "days_since_review": days,
                        "flagged_feedback": flagged_counts.get(document.id, 0),
                    },
                )
            )
        return drafts

    def _detect_missing_knowledge(self, now: datetime) -> list[GapDraft]:
        cutoff = now - timedelta(days=90)
        drafts: list[GapDraft] = []
        zero_rows = self.db.execute(
            select(
                KnowledgeQuery.normalized_query,
                func.count(),
                func.max(KnowledgeQuery.created_at),
                func.min(KnowledgeQuery.query_text),
            )
            .where(KnowledgeQuery.created_at >= cutoff, KnowledgeQuery.result_count == 0, KnowledgeQuery.normalized_query != "")
            .group_by(KnowledgeQuery.normalized_query)
            .having(func.count() >= 2)
            .limit(50)
        ).all()
        for normalized, count, last_at, sample in zero_rows:
            key_hash = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]
            drafts.append(
                GapDraft(
                    gap_key=f"missing_knowledge:queries:{key_hash}",
                    gap_type=KnowledgeGapType.missing_documentation,
                    topic=normalized[:300],
                    title=f"Queries with no knowledge result: {sample[:120]}",
                    description=(
                        f"{count} searches for similar terms returned no knowledge above the threshold in the last 90 days."
                    ),
                    priority=KnowledgeGapPriority.medium if count < 5 else KnowledgeGapPriority.high,
                    evidence={
                        "source": "zero_result_queries",
                        "query": sample[:500],
                        "count": int(count),
                        "last_seen_at": last_at.isoformat() if last_at else None,
                    },
                )
            )
        feedback_rows = self.db.execute(
            select(KnowledgeFeedback.comment, KnowledgeFeedback.created_at, func.count())
            .where(KnowledgeFeedback.kind == KnowledgeFeedbackKind.missing.value, KnowledgeFeedback.created_at >= cutoff)
            .group_by(KnowledgeFeedback.comment, KnowledgeFeedback.created_at)
            .order_by(KnowledgeFeedback.created_at.desc())
            .limit(100)
        ).all()
        grouped: dict[str, dict] = {}
        for comment, created_at, _count in feedback_rows:
            clean = " ".join((comment or "").split()).lower()
            if len(clean) < 3:
                clean = "missing knowledge reported without a description"
            bucket = grouped.setdefault(clean, {"count": 0, "last": created_at})
            bucket["count"] += 1
            if created_at and (bucket["last"] is None or created_at > bucket["last"]):
                bucket["last"] = created_at
        for clean, bucket in grouped.items():
            key_hash = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:16]
            drafts.append(
                GapDraft(
                    gap_key=f"missing_knowledge:feedback:{key_hash}",
                    gap_type=KnowledgeGapType.missing_documentation,
                    topic=clean[:300],
                    title=f"Missing knowledge reported: {clean[:120]}",
                    description="Users reported that knowledge is missing for this topic or query.",
                    priority=KnowledgeGapPriority.medium if bucket["count"] < 3 else KnowledgeGapPriority.high,
                    evidence={
                        "source": "feedback_missing",
                        "description": clean[:500],
                        "count": bucket["count"],
                        "last_seen_at": bucket["last"].isoformat() if bucket["last"] else None,
                    },
                )
            )
        return drafts

    # ------------------------------------------------------------------ persistence
    def scan(self) -> GapScanSummary:
        drafts = self.detect()
        now = _utcnow()
        summary = GapScanSummary(detected=len(drafts), scanned_at=now.isoformat())
        existing_by_key = {
            gap.gap_key: gap
            for gap in self.db.scalars(
                select(KnowledgeGap).where(KnowledgeGap.gap_key.in_([draft.gap_key for draft in drafts]))
            ).all()
        } if drafts else {}
        for draft in drafts:
            evidence = dict(draft.evidence)
            signature = _signature(evidence)
            evidence["signature"] = signature
            gap = existing_by_key.get(draft.gap_key)
            summary.by_type[draft.gap_type.value] = summary.by_type.get(draft.gap_type.value, 0) + 1
            summary.by_priority[draft.priority.value] = summary.by_priority.get(draft.priority.value, 0) + 1
            if gap is None:
                gap = KnowledgeGap(
                    gap_key=draft.gap_key,
                    gap_type=draft.gap_type,
                    service_id=draft.service_id,
                    title=draft.title[:300],
                    description=draft.description,
                    topic=(draft.topic or None),
                    evidence=evidence,
                    priority=draft.priority,
                    status=KnowledgeGapStatus.open,
                    occurrences=1,
                    first_detected_at=now,
                    last_detected_at=now,
                )
                self.db.add(gap)
                summary.created += 1
                continue
            previous_signature = (gap.evidence or {}).get("signature")
            changed = previous_signature != signature
            gap.last_detected_at = now
            gap.title = draft.title[:300]
            gap.description = draft.description
            gap.topic = draft.topic or gap.topic
            gap.evidence = evidence
            if gap.status in (KnowledgeGapStatus.resolved, KnowledgeGapStatus.dismissed):
                if changed:
                    gap.status = KnowledgeGapStatus.open
                    gap.priority = draft.priority
                    gap.service_id = draft.service_id or gap.service_id
                    gap.occurrences = gap.occurrences + 1
                    gap.reviewed_by = None
                    gap.reviewed_at = None
                    gap.resolution_note = None
                    summary.reopened += 1
                else:
                    summary.unchanged += 1
                continue
            if changed:
                gap.priority = draft.priority
                gap.service_id = draft.service_id or gap.service_id
                gap.occurrences = gap.occurrences + 1
                summary.updated += 1
            else:
                summary.unchanged += 1
        self.db.flush()
        return summary

    def review(self, gap: KnowledgeGap, *, status: KnowledgeGapStatus, priority: KnowledgeGapPriority | None, note: str | None, actor) -> KnowledgeGap:
        gap.status = status
        if priority is not None:
            gap.priority = priority
        gap.reviewed_by = actor.id if actor is not None else None
        gap.reviewed_at = _utcnow()
        if note is not None:
            gap.resolution_note = note[:2000] or None
        self.db.flush()
        return gap
