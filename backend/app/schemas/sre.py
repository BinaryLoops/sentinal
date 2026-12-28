from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    DataQualityStatus,
    ErrorBudgetStatus,
    IncidentSLOImpactStatus,
    MetricComparator,
    ReliabilityReportType,
    SLOAlertRule,
    SLOAlertStatus,
    SLODataSource,
    SLIType,
)
from app.schemas.common import ORMModel


class SLOCreate(BaseModel):
    service_id: uuid.UUID
    telemetry_target_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=2000)
    sli_type: SLIType
    data_source: SLODataSource
    metric_name: str | None = Field(default=None, max_length=200)
    metric_comparator: MetricComparator | None = None
    threshold_value: float | None = None
    threshold_unit: str | None = Field(default=None, max_length=32)
    target_percent: float = Field(gt=0, lt=100)
    window_days: int = Field(default=30, ge=1, le=365)
    evaluation_interval_seconds: int = Field(default=60, ge=30, le=86400)
    is_active: bool = True
    owner: str = Field(default="", max_length=160)
    labels: dict[str, Any] = Field(default_factory=dict)
    good_event_definition: str = Field(default="", max_length=500)
    bad_event_definition: str = Field(default="", max_length=500)
    burn_policy: Any | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Name cannot be blank")
        return stripped


class SLOUpdate(BaseModel):
    service_id: uuid.UUID | None = None
    telemetry_target_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    sli_type: SLIType | None = None
    data_source: SLODataSource | None = None
    metric_name: str | None = Field(default=None, max_length=200)
    metric_comparator: MetricComparator | None = None
    threshold_value: float | None = None
    threshold_unit: str | None = Field(default=None, max_length=32)
    target_percent: float | None = Field(default=None, gt=0, lt=100)
    window_days: int | None = Field(default=None, ge=1, le=365)
    evaluation_interval_seconds: int | None = Field(default=None, ge=30, le=86400)
    is_active: bool | None = None
    owner: str | None = Field(default=None, max_length=160)
    labels: dict[str, Any] | None = None
    good_event_definition: str | None = Field(default=None, max_length=500)
    bad_event_definition: str | None = Field(default=None, max_length=500)
    burn_policy: Any | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        stripped = value.strip()
        if not stripped:
            raise ValueError("Name cannot be blank")
        return stripped


class SLORead(ORMModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    service_id: uuid.UUID
    telemetry_target_id: uuid.UUID | None = None
    name: str
    description: str
    sli_type: SLIType
    data_source: SLODataSource
    metric_name: str | None = None
    metric_comparator: MetricComparator | None = None
    threshold_value: float | None = None
    threshold_unit: str | None = None
    target_percent: float
    window_days: int
    evaluation_interval_seconds: int
    is_active: bool
    owner: str
    labels: dict[str, Any] = Field(default_factory=dict)
    good_event_definition: str
    bad_event_definition: str
    burn_policy: Any | None = None
    version: int
    last_evaluated_at: datetime | None = None
    last_status: ErrorBudgetStatus | None = None
    last_sli_percent: float | None = None
    last_budget_remaining_percent: float | None = None
    last_burn_rate: float | None = None
    created_by: uuid.UUID | None = None
    updated_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class SLOVersionRead(ORMModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    version: int
    change_type: str
    change_summary: str
    changed_fields: list[str] = Field(default_factory=list)
    snapshot: dict[str, Any] = Field(default_factory=dict)
    changed_by: uuid.UUID | None = None
    created_at: datetime


class BudgetSnapshotRead(ORMModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    as_of: datetime
    window_start: datetime
    window_end: datetime
    window_minutes: int
    target_percent: float
    total_events: int
    good_events: int
    bad_events: int
    excluded_events: int
    sli_percent: float | None = None
    allowed_bad_ratio: float
    budget_total_minutes: float
    budget_consumed_minutes: float
    budget_remaining_minutes: float
    budget_remaining_percent: float | None = None
    burn_rate: float | None = None
    burn_classification: str
    time_to_exhaustion_minutes: float | None = None
    status: ErrorBudgetStatus
    data_quality_status: DataQualityStatus
    data_quality: dict[str, Any] = Field(default_factory=dict)
    computed_at: datetime | None = None


class BurnSampleRead(ORMModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    observed_at: datetime
    rule: str
    window_seconds: int
    good_events: int
    bad_events: int
    total_events: int
    sli_percent: float | None = None
    burn_rate: float | None = None
    threshold: float
    exceeded: bool
    status: ErrorBudgetStatus


class SLOAlertRead(ORMModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    rule: SLOAlertRule
    severity: str
    status: SLOAlertStatus
    threshold: float
    short_window_seconds: int | None = None
    long_window_seconds: int | None = None
    short_burn_rate: float | None = None
    long_burn_rate: float | None = None
    max_burn_rate: float | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    first_triggered_at: datetime | None = None
    last_evaluated_at: datetime | None = None
    resolved_at: datetime | None = None
    linked_alert_id: uuid.UUID | None = None
    linked_incident_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class SLOAlertTransitionRead(ORMModel):
    id: uuid.UUID
    alert_id: uuid.UUID
    slo_id: uuid.UUID
    from_status: str | None = None
    to_status: str
    reason: str
    burn_rate: float | None = None
    observed_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class IncidentLinkRead(ORMModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    incident_id: uuid.UUID
    status: IncidentSLOImpactStatus
    evidence_sufficient: bool
    link_basis: str
    causal_claim: str
    impact_started_at: datetime
    impact_ended_at: datetime | None = None
    impact_minutes: float
    total_events: int
    good_events: int
    bad_events: int
    sli_percent: float | None = None
    estimated_budget_minutes: float
    potential_budget_minutes: float | None = None
    actual_budget_minutes: float | None = None
    budget_impact_percent: float | None = None
    peak_burn_rate: float | None = None
    threatens_objective: bool
    threat_reason: str
    actual_impact_recorded_at: datetime | None = None
    notes: str
    created_at: datetime
    updated_at: datetime
    incident_reference: str | None = None
    incident_title: str | None = None
    incident_status: str | None = None
    incident_severity: str | None = None
    slo_name: str | None = None


class RecommendationRead(BaseModel):
    code: str
    severity: str
    message: str
    rationale: str
    advisory: bool = True
    requires_approval: bool = True


class SLOBrief(BaseModel):
    id: uuid.UUID
    name: str
    service_id: uuid.UUID
    service_name: str | None = None
    sli_type: SLIType
    data_source: SLODataSource
    target_percent: float
    window_days: int
    last_status: ErrorBudgetStatus | None = None
    last_budget_remaining_percent: float | None = None

    @classmethod
    def from_slo(cls, slo, service_name: str | None = None) -> "SLOBrief":
        return cls(
            id=slo.id,
            name=slo.name,
            service_id=slo.service_id,
            service_name=service_name,
            sli_type=slo.sli_type,
            data_source=slo.data_source,
            target_percent=slo.target_percent,
            window_days=slo.window_days,
            last_status=slo.last_status,
            last_budget_remaining_percent=slo.last_budget_remaining_percent,
        )


class SLOListItem(BaseModel):
    slo: SLORead
    service_name: str | None = None
    latest_snapshot: BudgetSnapshotRead | None = None
    open_alerts: int = 0


class SLODetail(BaseModel):
    slo: SLORead
    service_name: str | None = None
    latest_snapshot: BudgetSnapshotRead | None = None
    recommendations: list[RecommendationRead] = Field(default_factory=list)
    alerts: list[SLOAlertRead] = Field(default_factory=list)
    incidents: list[IncidentLinkRead] = Field(default_factory=list)


class EvaluationRequest(BaseModel):
    as_of: datetime | None = None


class BurnRuleEvaluationRead(BaseModel):
    rule: str
    threshold: float
    short_window_seconds: int
    long_window_seconds: int
    short_burn_rate: float | None = None
    long_burn_rate: float | None = None
    max_burn_rate: float | None = None
    exceeded: bool
    pending: bool
    reason: str


class BudgetComputationRead(BaseModel):
    total_events: int
    good_events: int
    bad_events: int
    excluded_events: int
    sli_percent: float | None = None
    allowed_bad_ratio: float
    budget_total_minutes: float
    budget_consumed_minutes: float
    budget_remaining_minutes: float
    budget_remaining_percent: float | None = None
    burn_rate: float | None = None
    burn_classification: str
    time_to_exhaustion_minutes: float | None = None
    status: ErrorBudgetStatus
    data_quality_status: DataQualityStatus
    data_quality: dict[str, Any] = Field(default_factory=dict)


class EvaluationRead(BaseModel):
    slo_id: uuid.UUID
    as_of: datetime
    window_start: datetime
    window_end: datetime
    window_minutes: int
    computation: BudgetComputationRead
    burn_rules: list[BurnRuleEvaluationRead] = Field(default_factory=list)
    snapshot: BudgetSnapshotRead | None = None
    burn_samples: list[BurnSampleRead] = Field(default_factory=list)


class BudgetRead(BaseModel):
    slo_id: uuid.UUID
    as_of: datetime
    window_start: datetime
    window_end: datetime
    computation: BudgetComputationRead
    burn_rules: list[BurnRuleEvaluationRead] = Field(default_factory=list)


class RecalculateRequest(BaseModel):
    start: datetime
    end: datetime
    step_hours: int = Field(default=1, ge=1, le=24)


class RecalculateRead(BaseModel):
    slo_id: uuid.UUID
    snapshots_created: int
    snapshots: list[BudgetSnapshotRead] = Field(default_factory=list)


class OverviewCounts(BaseModel):
    active_slos: int
    healthy: int
    warning: int
    critical: int
    exhausted: int
    insufficient_data: int
    firing_alerts: int
    pending_alerts: int


class AtRiskItem(BaseModel):
    slo: SLOBrief
    status: ErrorBudgetStatus | None = None
    sli_percent: float | None = None
    budget_remaining_percent: float | None = None
    burn_rate: float | None = None
    burn_classification: str | None = None
    data_quality_status: DataQualityStatus | None = None
    as_of: datetime | None = None


class AlertItem(BaseModel):
    id: uuid.UUID
    slo_id: uuid.UUID
    slo_name: str | None = None
    service_name: str | None = None
    rule: SLOAlertRule
    severity: str
    status: SLOAlertStatus
    threshold: float
    short_burn_rate: float | None = None
    long_burn_rate: float | None = None
    max_burn_rate: float | None = None
    message: str
    first_triggered_at: datetime | None = None
    last_evaluated_at: datetime | None = None
    linked_alert_id: uuid.UUID | None = None
    linked_incident_id: uuid.UUID | None = None


class IncidentImpactRead(BaseModel):
    link: IncidentLinkRead
    incident_id: uuid.UUID
    incident_reference: str
    incident_title: str
    incident_severity: str
    incident_status: str
    slo_id: uuid.UUID
    slo_name: str


class OverviewRead(BaseModel):
    totals: OverviewCounts
    by_status: dict[str, int]
    slos_at_risk: list[AtRiskItem] = Field(default_factory=list)
    alerts: list[AlertItem] = Field(default_factory=list)
    incident_impacts: list[IncidentImpactRead] = Field(default_factory=list)


class ViolationRead(BaseModel):
    kind: str
    slo: SLOBrief
    message: str
    occurred_at: datetime
    snapshot: BudgetSnapshotRead | None = None
    transition: SLOAlertTransitionRead | None = None


class ServiceRiskRead(BaseModel):
    service_id: uuid.UUID
    service_name: str
    slo_count: int
    worst_status: str
    remaining_percent_min: float | None = None
    at_risk_slos: list[dict[str, Any]] = Field(default_factory=list)


class RecommendationItem(BaseModel):
    slo: SLOBrief
    recommendations: list[RecommendationRead] = Field(default_factory=list)


class ReportCreate(BaseModel):
    report_type: ReliabilityReportType
    period_start: datetime
    period_end: datetime
    service_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=160)


class ReportRead(ORMModel):
    id: uuid.UUID
    title: str
    report_type: ReliabilityReportType
    period_start: datetime
    period_end: datetime
    service_id: uuid.UUID | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)
    content: dict[str, Any] = Field(default_factory=dict)
    generated_by: uuid.UUID | None = None
    generated_at: datetime
    created_at: datetime


class EvaluateDueResult(BaseModel):
    evaluated: int
    as_of: datetime
