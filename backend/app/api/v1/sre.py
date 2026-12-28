from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import NotFoundError
from app.models.enums import (
    DataQualityStatus,
    ErrorBudgetStatus,
    ReliabilityReportType,
    SLODataSource,
    SLIType,
)
from app.models.service import Service
from app.models.slo import SLOIncidentLink, SLOAlert, SLOAlertTransition, SLOBudgetSnapshot
from app.schemas.common import Page
from app.schemas.sre import (
    AlertItem,
    AtRiskItem,
    BudgetRead,
    BudgetSnapshotRead,
    BurnRuleEvaluationRead,
    BurnSampleRead,
    EvaluationRead,
    EvaluationRequest,
    EvaluateDueResult,
    IncidentImpactRead,
    IncidentLinkRead,
    OverviewCounts,
    OverviewRead,
    RecalculateRead,
    RecalculateRequest,
    RecommendationItem,
    ReportCreate,
    ReportRead,
    ServiceRiskRead,
    SLOAlertRead,
    SLOAlertTransitionRead,
    SLOCreate,
    SLODetail,
    SLOListItem,
    SLORead,
    SLOBrief,
    SLOUpdate,
    SLOVersionRead,
    ViolationRead,
)
from app.services.sre_service import SREService, ensure_aware

router = APIRouter(prefix="/sre", tags=["sre"])


def _service_name_map(db, service_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not service_ids:
        return {}
    return dict(db.execute(select(Service.id, Service.name).where(Service.id.in_(service_ids))).all())


def _computation_dict(comp) -> dict:
    return comp.as_dict()


def _burn_rule_read(entry: dict) -> BurnRuleEvaluationRead:
    rule = entry["rule"]
    return BurnRuleEvaluationRead(
        rule=rule["rule"],
        threshold=float(rule["threshold"]),
        short_window_seconds=int(entry["short_seconds"]),
        long_window_seconds=int(entry["long_seconds"]),
        short_burn_rate=entry.get("short_burn_rate"),
        long_burn_rate=entry.get("long_burn_rate"),
        max_burn_rate=entry.get("max_burn_rate"),
        exceeded=bool(entry.get("exceeded")),
        pending=bool(entry.get("pending")),
        reason=str(entry.get("reason", "")),
    )


def _evaluation_read(slo_id: uuid.UUID, result: dict) -> EvaluationRead:
    snapshot = result.get("snapshot")
    samples = result.get("burn_samples") or []
    return EvaluationRead(
        slo_id=slo_id,
        as_of=ensure_aware(result["as_of"]),
        window_start=ensure_aware(result["window_start"]),
        window_end=ensure_aware(result["window_end"]),
        window_minutes=result["window_minutes"],
        computation=_computation_dict(result["computation"]),
        burn_rules=[_burn_rule_read(entry) for entry in result["burn_rules"]],
        snapshot=BudgetSnapshotRead.model_validate(snapshot) if snapshot is not None else None,
        burn_samples=[BurnSampleRead.model_validate(sample) for sample in samples],
    )


def _alert_item(alert: SLOAlert, slo_name: str | None, service_name: str | None) -> AlertItem:
    return AlertItem(
        id=alert.id,
        slo_id=alert.slo_id,
        slo_name=slo_name,
        service_name=service_name,
        rule=alert.rule,
        severity=alert.severity,
        status=alert.status,
        threshold=alert.threshold,
        short_burn_rate=alert.short_burn_rate,
        long_burn_rate=alert.long_burn_rate,
        max_burn_rate=alert.max_burn_rate,
        message=alert.message,
        first_triggered_at=alert.first_triggered_at,
        last_evaluated_at=alert.last_evaluated_at,
        linked_alert_id=alert.linked_alert_id,
        linked_incident_id=alert.linked_incident_id,
    )


def _link_read(link: SLOIncidentLink, incident=None, slo_name: str | None = None) -> IncidentLinkRead:
    item = IncidentLinkRead.model_validate(link)
    if incident is not None:
        item.incident_reference = incident.reference
        item.incident_title = incident.title
        item.incident_status = incident.status.value if hasattr(incident.status, "value") else str(incident.status)
        item.incident_severity = (
            incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity)
        )
    item.slo_name = slo_name
    return item


def _at_risk_item(slo, snapshot: SLOBudgetSnapshot | None, service_name: str | None) -> AtRiskItem:
    status_value = snapshot.status if snapshot is not None else slo.last_status
    return AtRiskItem(
        slo=SLOBrief.from_slo(slo, service_name),
        status=status_value,
        sli_percent=snapshot.sli_percent if snapshot is not None else slo.last_sli_percent,
        budget_remaining_percent=snapshot.budget_remaining_percent
        if snapshot is not None
        else slo.last_budget_remaining_percent,
        burn_rate=snapshot.burn_rate if snapshot is not None else slo.last_burn_rate,
        burn_classification=snapshot.burn_classification if snapshot is not None else None,
        data_quality_status=snapshot.data_quality_status if snapshot is not None else None,
        as_of=snapshot.as_of if snapshot is not None else slo.last_evaluated_at,
    )


def _detail(db, slo) -> SLODetail:
    service = db.get(Service, slo.service_id)
    service_name = service.name if service is not None else None
    snapshot = SREService(db).latest_snapshot(slo.id)
    links = SREService(db).incident_links(slo.id)
    alerts = SREService(db).slo_alerts(slo.id)
    return SLODetail(
        slo=SLORead.model_validate(slo),
        service_name=service_name,
        latest_snapshot=BudgetSnapshotRead.model_validate(snapshot) if snapshot is not None else None,
        recommendations=SREService(db).recommendations(slo, snapshot),
        alerts=[SLOAlertRead.model_validate(alert) for alert in alerts],
        incidents=[_link_read(link, incident, slo.name) for link, incident in links],
    )


# ------------------------------------------------------------------ overview
@router.get("/overview", response_model=OverviewRead, summary="SRE dashboard overview")
def sre_overview(db: DbSession, user: CurrentUser) -> OverviewRead:
    from app.models.slo import SLO

    service = SREService(db)
    overview = service.overview()
    alert_slo_ids = {alert.slo_id for alert in overview["alerts"]}
    alert_slos = {
        slo.id: slo
        for slo in db.scalars(select(SLO).where(SLO.id.in_(alert_slo_ids))).all()
    } if alert_slo_ids else {}
    service_ids = {item["slo"].service_id for item in overview["slos_at_risk"]}
    service_ids.update(slo.service_id for slo in alert_slos.values())
    service_ids.update(item["slo"].service_id for item in overview["incident_impacts"])
    names = _service_name_map(db, service_ids)

    incident_impacts = []
    for item in overview["incident_impacts"]:
        incident_impacts.append(
            IncidentImpactRead(
                link=_link_read(item["link"], item["incident"], item["slo"].name),
                incident_id=item["incident"].id,
                incident_reference=item["incident"].reference,
                incident_title=item["incident"].title,
                incident_severity=item["incident"].severity.value,
                incident_status=item["incident"].status.value,
                slo_id=item["slo"].id,
                slo_name=item["slo"].name,
            )
        )
    return OverviewRead(
        totals=OverviewCounts(**overview["totals"]),
        by_status=overview["by_status"],
        slos_at_risk=[
            _at_risk_item(item["slo"], item["snapshot"], names.get(item["slo"].service_id))
            for item in overview["slos_at_risk"]
        ],
        alerts=[
            _alert_item(
                alert,
                alert_slos[alert.slo_id].name if alert.slo_id in alert_slos else None,
                names.get(alert_slos[alert.slo_id].service_id) if alert.slo_id in alert_slos else None,
            )
            for alert in overview["alerts"]
        ],
        incident_impacts=incident_impacts,
    )


# ---------------------------------------------------------------------- SLOs
@router.get("/slos", response_model=Page[SLOListItem], summary="List SLOs")
def list_slos(
    db: DbSession,
    user: CurrentUser,
    service_id: uuid.UUID | None = None,
    status_filter: ErrorBudgetStatus | None = Query(default=None, alias="status"),
    sli_type: SLIType | None = None,
    data_source: SLODataSource | None = None,
    is_active: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[SLOListItem]:
    service = SREService(db)
    slos, total = service.list_slos(
        service_id=service_id,
        status=status_filter,
        sli_type=sli_type,
        data_source=data_source,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    names = _service_name_map(db, {slo.service_id for slo in slos})
    items: list[SLOListItem] = []
    for slo in slos:
        snapshot = service.latest_snapshot(slo.id)
        open_alerts = sum(
            1
            for alert in service.slo_alerts(slo.id)
            if alert.status.value in ("firing", "pending")
        )
        items.append(
            SLOListItem(
                slo=SLORead.model_validate(slo),
                service_name=names.get(slo.service_id),
                latest_snapshot=BudgetSnapshotRead.model_validate(snapshot) if snapshot is not None else None,
                open_alerts=open_alerts,
            )
        )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/slos", response_model=SLODetail, status_code=status.HTTP_201_CREATED, summary="Create an SLO")
def create_slo(payload: SLOCreate, db: DbSession, user: CurrentUser) -> SLODetail:
    slo = SREService(db).create_slo(payload, user.id)
    return _detail(db, slo)


@router.get("/slos/{slo_id}", response_model=SLODetail, summary="Get SLO detail")
def get_slo(slo_id: uuid.UUID, db: DbSession, user: CurrentUser) -> SLODetail:
    slo = SREService(db).get_slo(slo_id)
    return _detail(db, slo)


@router.patch("/slos/{slo_id}", response_model=SLODetail, summary="Update an SLO")
def update_slo(slo_id: uuid.UUID, payload: SLOUpdate, db: DbSession, user: CurrentUser) -> SLODetail:
    slo = SREService(db).update_slo(slo_id, payload, user.id)
    return _detail(db, slo)


@router.delete("/slos/{slo_id}", response_model=None, status_code=status.HTTP_204_NO_CONTENT, summary="Delete an SLO")
def delete_slo(slo_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    SREService(db).delete_slo(slo_id)


@router.get("/slos/{slo_id}/versions", response_model=list[SLOVersionRead], summary="SLO configuration history")
def list_slo_versions(
    slo_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[SLOVersionRead]:
    versions = SREService(db).list_versions(slo_id, limit=limit)
    return [SLOVersionRead.model_validate(version) for version in versions]


@router.post("/slos/{slo_id}/evaluate", response_model=EvaluationRead, summary="Evaluate an SLO now")
def evaluate_slo(
    slo_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    payload: EvaluationRequest | None = None,
) -> EvaluationRead:
    service = SREService(db)
    slo = service.get_slo(slo_id)
    as_of = payload.as_of if payload is not None else None
    result = service.evaluate_slo(slo, as_of=as_of, persist=True, evaluate_alerts=True)
    return _evaluation_read(slo.id, result)


@router.get("/slos/{slo_id}/budget", response_model=BudgetRead, summary="Deterministic error-budget calculation")
def get_slo_budget(
    slo_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    as_of: datetime | None = None,
) -> BudgetRead:
    service = SREService(db)
    slo = service.get_slo(slo_id)
    result = service.evaluate_slo(slo, as_of=as_of, persist=False)
    return BudgetRead(
        slo_id=slo.id,
        as_of=ensure_aware(result["as_of"]),
        window_start=ensure_aware(result["window_start"]),
        window_end=ensure_aware(result["window_end"]),
        computation=_computation_dict(result["computation"]),
        burn_rules=[_burn_rule_read(entry) for entry in result["burn_rules"]],
    )


@router.get("/slos/{slo_id}/status", response_model=SLODetail, summary="Current SLO status and recommendations")
def get_slo_status(slo_id: uuid.UUID, db: DbSession, user: CurrentUser) -> SLODetail:
    return _detail(db, SREService(db).get_slo(slo_id))


@router.get(
    "/slos/{slo_id}/snapshots",
    response_model=list[BudgetSnapshotRead],
    summary="Historical budget evaluation snapshots",
)
def list_slo_snapshots(
    slo_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[BudgetSnapshotRead]:
    snapshots = SREService(db).snapshots(slo_id, limit=limit)
    return [BudgetSnapshotRead.model_validate(snapshot) for snapshot in snapshots]


@router.get(
    "/slos/{slo_id}/burn-history",
    response_model=list[BurnSampleRead],
    summary="Historical burn-rate samples",
)
def get_burn_history(
    slo_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    rule: str | None = Query(default=None),
    window_seconds: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[BurnSampleRead]:
    samples = SREService(db).burn_history(
        slo_id, rule=rule, window_seconds=window_seconds, limit=limit
    )
    return [BurnSampleRead.model_validate(sample) for sample in samples]


@router.get(
    "/slos/{slo_id}/alert-history",
    response_model=list[SLOAlertTransitionRead],
    summary="SLO alert transition history",
)
def get_alert_history(
    slo_id: uuid.UUID, db: DbSession, user: CurrentUser, limit: int = Query(default=100, ge=1, le=500)
) -> list[SLOAlertTransitionRead]:
    transitions = SREService(db).alert_history(slo_id, limit=limit)
    return [SLOAlertTransitionRead.model_validate(transition) for transition in transitions]


@router.get(
    "/slos/{slo_id}/incidents",
    response_model=list[IncidentLinkRead],
    summary="Incidents linked to an SLO",
)
def list_slo_incidents(slo_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[IncidentLinkRead]:
    service = SREService(db)
    slo = service.get_slo(slo_id)
    return [
        _link_read(link, incident, slo.name)
        for link, incident in service.incident_links(slo_id)
    ]


@router.post(
    "/slos/{slo_id}/recalculate",
    response_model=RecalculateRead,
    summary="Recalculate historical error budgets from stored telemetry",
)
def recalculate_slo(
    slo_id: uuid.UUID, payload: RecalculateRequest, db: DbSession, user: CurrentUser
) -> RecalculateRead:
    snapshots = SREService(db).recalculate(
        slo_id, payload.start, payload.end, step_hours=payload.step_hours
    )
    return RecalculateRead(
        slo_id=slo_id,
        snapshots_created=len(snapshots),
        snapshots=[BudgetSnapshotRead.model_validate(snapshot) for snapshot in snapshots],
    )


# ---------------------------------------------------------------- org views
@router.post("/evaluate", response_model=EvaluateDueResult, summary="Evaluate active SLOs now")
def evaluate_due_slos(db: DbSession, user: CurrentUser) -> EvaluateDueResult:
    from app.services.sre_service import utcnow

    service = SREService(db)
    now = utcnow()
    from app.models.slo import SLO

    slos = list(db.scalars(select(SLO).where(SLO.is_active.is_(True))).all())
    for slo in slos:
        service.evaluate_slo(slo, as_of=now, persist=True, evaluate_alerts=True, commit=False)
    db.commit()
    return EvaluateDueResult(evaluated=len(slos), as_of=now)


@router.get("/violations", response_model=list[ViolationRead], summary="SLO violations")
def list_violations(
    db: DbSession, user: CurrentUser, limit: int = Query(default=50, ge=1, le=200)
) -> list[ViolationRead]:
    items = SREService(db).violations(limit=limit)
    names = _service_name_map(db, {item["slo"].service_id for item in items})
    result: list[ViolationRead] = []
    for item in items:
        slo = item["slo"]
        result.append(
            ViolationRead(
                kind=item["kind"],
                slo=SLOBrief.from_slo(slo, names.get(slo.service_id)),
                message=item["message"],
                occurred_at=ensure_aware(item["occurred_at"]),
                snapshot=BudgetSnapshotRead.model_validate(item["snapshot"]) if item.get("snapshot") else None,
                transition=SLOAlertTransitionRead.model_validate(item["transition"])
                if item.get("transition") is not None
                else None,
            )
        )
    return result


@router.get("/risks/services", response_model=list[ServiceRiskRead], summary="Services at risk")
def list_service_risks(
    db: DbSession, user: CurrentUser, limit: int = Query(default=50, ge=1, le=200)
) -> list[ServiceRiskRead]:
    return [ServiceRiskRead(**entry) for entry in SREService(db).services_at_risk(limit=limit)]


@router.get(
    "/incident-impacts",
    response_model=list[IncidentImpactRead],
    summary="Incident-to-SLO impact across the organization",
)
def list_incident_impacts(
    db: DbSession, user: CurrentUser, limit: int = Query(default=100, ge=1, le=300)
) -> list[IncidentImpactRead]:
    return [
        IncidentImpactRead(
            link=_link_read(item["link"], item["incident"], item["slo"].name),
            incident_id=item["incident"].id,
            incident_reference=item["incident"].reference,
            incident_title=item["incident"].title,
            incident_severity=item["incident"].severity.value,
            incident_status=item["incident"].status.value,
            slo_id=item["slo"].id,
            slo_name=item["slo"].name,
        )
        for item in SREService(db).incident_impacts(limit=limit)
    ]


@router.get(
    "/recommendations",
    response_model=list[RecommendationItem],
    summary="Advisory SRE policy recommendations",
)
def list_sre_recommendations(
    db: DbSession, user: CurrentUser, limit: int = Query(default=50, ge=1, le=200)
) -> list[RecommendationItem]:
    from app.models.slo import SLO

    service = SREService(db)
    slos = list(
        db.scalars(
            select(SLO).where(SLO.is_active.is_(True)).order_by(SLO.name.asc()).limit(limit)
        ).all()
    )
    names = _service_name_map(db, {slo.service_id for slo in slos})
    return [
        RecommendationItem(
            slo=SLOBrief.from_slo(slo, names.get(slo.service_id)),
            recommendations=service.recommendations(slo),
        )
        for slo in slos
    ]


# ------------------------------------------------------------------- reports
@router.post(
    "/reports",
    response_model=ReportRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a reproducible reliability report",
)
def create_reliability_report(payload: ReportCreate, db: DbSession, user: CurrentUser) -> ReportRead:
    report = SREService(db).generate_report(
        report_type=payload.report_type,
        period_start=payload.period_start,
        period_end=payload.period_end,
        service_id=payload.service_id,
        title=payload.title,
        actor_id=user.id,
    )
    return ReportRead.model_validate(report)


@router.get("/reports", response_model=Page[ReportRead], summary="List reliability reports")
def list_reliability_reports(
    db: DbSession,
    user: CurrentUser,
    report_type: ReliabilityReportType | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[ReportRead]:
    reports, total = SREService(db).list_reports(
        report_type=report_type, service_id=service_id, limit=limit, offset=offset
    )
    return Page(
        items=[ReportRead.model_validate(report) for report in reports],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/reports/{report_id}", response_model=ReportRead, summary="Get a reliability report")
def get_reliability_report(report_id: uuid.UUID, db: DbSession, user: CurrentUser) -> ReportRead:
    return ReportRead.model_validate(SREService(db).get_report(report_id))
