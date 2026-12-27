import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import (
    AlertSeverity,
    DetectionEventStatus,
    DetectionKind,
    InvestigationStatus,
    ServiceStatus,
)


class EvidenceRead(BaseModel):
    id: str
    type: str
    source: str
    summary: str
    observed_at: str | None = None
    value: float | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class RootCauseCandidateRead(BaseModel):
    id: str
    hypothesis: str
    category: str
    confidence: float
    rationale: str = ""
    supporting_evidence: list[EvidenceRead] = Field(default_factory=list)
    contradicting_evidence: list[EvidenceRead] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class CorrelationRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    alert_count: int = 0
    service_count: int | None = None
    score: float | None = None
    confidence: float | None = None
    summary: str = ""
    edges: list[dict[str, Any]] = Field(default_factory=list)
    alerts: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: str | None = None


class HypothesisRead(BaseModel):
    id: str
    statement: str
    category: str = "unknown"
    confidence: float
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    rationale: str = ""


class RecommendationRead(BaseModel):
    action: str
    rationale: str = ""
    risk: str = "low"


class InvestigationRead(BaseModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    trigger: str
    status: InvestigationStatus
    provider: str
    model: str | None = None
    llm_used: bool = False
    summary: str
    likely_root_cause: str | None = None
    confidence: float | None = None
    hypotheses: list[HypothesisRead] = Field(default_factory=list)
    evidence: list[EvidenceRead] = Field(default_factory=list)
    recommendations: list[RecommendationRead] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    knowledge_references: list[dict] = Field(default_factory=list)
    knowledge_used: bool = False
    duration_ms: int = 0
    created_by: uuid.UUID | None = None
    created_at: datetime


class IncidentIntelligenceRead(BaseModel):
    incident_id: uuid.UUID
    incident_reference: str
    incident_status: str
    investigation_status: InvestigationStatus
    generated_at: datetime
    confidence: float | None = None
    correlation: CorrelationRead = Field(default_factory=CorrelationRead)
    root_causes: list[RootCauseCandidateRead] = Field(default_factory=list)
    evidence: list[EvidenceRead] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    affected_targets: list[str] = Field(default_factory=list)
    latest_investigation: InvestigationRead | None = None
    investigation_count: int = 0


class DetectionEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    service_id: uuid.UUID | None
    service_name: str | None = None
    target_id: uuid.UUID | None
    target_name: str | None = None
    metric: str
    kind: DetectionKind
    status: DetectionEventStatus
    severity: AlertSeverity
    title: str
    message: str
    value: float | None
    baseline: float | None
    score: float
    fingerprint: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    detected_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    alert_id: uuid.UUID | None


class DetectionRunRead(BaseModel):
    evaluated_targets: int = 0
    metrics_analyzed: int = 0
    findings: int = 0
    created: int = 0
    updated: int = 0
    resolved: int = 0
    alerts_created: int = 0
    alerts_updated: int = 0
    alerts_resolved: int = 0
    enabled: bool = True


class DetectionConfigUpdate(BaseModel):
    enabled: bool | None = None
    ewma_alpha: float | None = Field(default=None, ge=0.01, le=1.0)
    anomaly_sigma: float | None = Field(default=None, ge=1.0, le=10.0)
    min_baseline_samples: int | None = Field(default=None, ge=3, le=200)
    rate_of_change_percent_per_minute: float | None = Field(default=None, ge=1.0, le=500.0)
    forecast_horizon_minutes: int | None = Field(default=None, ge=5, le=720)
    missing_telemetry_cycles: int | None = Field(default=None, ge=1, le=100)
    correlation_min_score: float | None = Field(default=None, ge=0.1, le=0.95)
    auto_correlate: bool | None = None
    cpu_threshold: float | None = Field(default=None, ge=1.0, le=100.0)
    memory_threshold: float | None = Field(default=None, ge=1.0, le=100.0)
    disk_threshold: float | None = Field(default=None, ge=1.0, le=100.0)

    @model_validator(mode="after")
    def require_something(self) -> "DetectionConfigUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one setting must be provided")
        return self


class DetectionConfigRead(BaseModel):
    service_id: uuid.UUID
    overrides: dict[str, Any]
    effective: dict[str, Any]


class ServiceDependencyCreate(BaseModel):
    depends_on_service_id: uuid.UUID
    description: str = Field(default="", max_length=300)


class ServiceDependencyRead(BaseModel):
    id: uuid.UUID
    service_id: uuid.UUID
    service_name: str
    depends_on_service_id: uuid.UUID
    depends_on_name: str
    depends_on_status: ServiceStatus
    description: str
    created_at: datetime


class TopologyNodeRead(BaseModel):
    id: uuid.UUID
    name: str
    status: ServiceStatus
    tier: str


class TopologyEdgeRead(BaseModel):
    service_id: uuid.UUID
    depends_on_service_id: uuid.UUID
    description: str


class TopologyRead(BaseModel):
    nodes: list[TopologyNodeRead]
    edges: list[TopologyEdgeRead]
