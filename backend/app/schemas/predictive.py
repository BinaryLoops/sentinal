from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ORMRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PredictiveRiskRead(ORMRead):
    id: uuid.UUID
    target_id: uuid.UUID | None = None
    target_name: str | None = None
    service_id: uuid.UUID | None = None
    service_name: str | None = None
    risk_type: str
    metric: str
    label: str
    severity: str
    probability: float
    confidence: float
    horizon_hours: int
    predicted_value: float
    threshold: float
    lower_bound: float | None = None
    upper_bound: float | None = None
    predicted_at: datetime | None = None
    status: str
    method: str
    model_version: str
    statement: str
    evidence: dict = Field(default_factory=dict)
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None
    resolution_note: str = ""
    advisory: bool = True
    creates_incident: bool = False


class PredictiveAnomalyRead(ORMRead):
    id: uuid.UUID
    target_id: uuid.UUID
    target_name: str | None = None
    verdict: str
    score: float
    severity: str | None = None
    dominant_metric: str | None = None
    suppressed: bool
    method: str
    context: dict = Field(default_factory=dict)
    evaluated_at: datetime


class BehaviorProfileRead(ORMRead):
    id: uuid.UUID
    target_id: uuid.UUID
    target_name: str | None = None
    metric: str
    sample_count: int
    window_start: datetime | None = None
    window_end: datetime | None = None
    algorithm_version: str
    profile: dict = Field(default_factory=dict)
    computed_at: datetime


class ModelVersionRead(ORMRead):
    id: uuid.UUID
    version: str
    status: str
    parameters: dict = Field(default_factory=dict)
    metrics: dict = Field(default_factory=dict)
    dataset: dict = Field(default_factory=dict)
    notes: str = ""
    created_at: datetime
    promoted_at: datetime | None = None
    retired_at: datetime | None = None


class ModelRead(ORMRead):
    id: uuid.UUID
    name: str
    kind: str
    description: str
    algorithm: str
    versions: list[ModelVersionRead]
    active_version: str | None = None


class EvaluationRead(ORMRead):
    id: uuid.UUID
    model_name: str
    model_version: str
    dataset_name: str
    seed: int
    parameters: dict = Field(default_factory=dict)
    metrics: dict = Field(default_factory=dict)
    baseline_metrics: dict = Field(default_factory=dict)
    gate_results: dict = Field(default_factory=dict)
    passed_gate: bool
    sample_count: int
    duration_ms: int
    created_at: datetime


class DriftSnapshotRead(ORMRead):
    id: uuid.UUID
    scope: str
    model_name: str
    target_id: uuid.UUID | None = None
    metric: str
    psi: float
    mean_shift_sigma: float
    status: str
    baseline_samples: int
    current_samples: int
    details: dict = Field(default_factory=dict)
    created_at: datetime


class ModelEventRead(ORMRead):
    id: uuid.UUID
    model_version: str
    event_type: str
    actor_email: str
    details: dict = Field(default_factory=dict)
    created_at: datetime


class FeedbackCreate(BaseModel):
    subject_type: str = "risk"
    subject_id: str = ""
    risk_id: uuid.UUID | None = None
    label: str
    note: str = ""
    details: dict | None = None


class FeedbackRead(ORMRead):
    id: uuid.UUID
    subject_type: str
    subject_id: str
    risk_id: uuid.UUID | None = None
    model_name: str
    label: str
    note: str
    actor_email: str
    created_at: datetime


class AnalyzeRequest(BaseModel):
    lookback_days: int = Field(default=14, ge=1, le=60)


class CandidateCreate(BaseModel):
    version: str = Field(min_length=1, max_length=40)
    parameters: dict | None = None
    notes: str = ""


class EvaluateRequest(BaseModel):
    version: str | None = None
    seed: int = Field(default=42, ge=0, le=100000)


class PromoteRequest(BaseModel):
    version: str


class RollbackRequest(BaseModel):
    version: str | None = None
