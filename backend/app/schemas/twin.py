from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    RemediationActionType,
    SimulationCategory,
    TwinDependencyType,
    TwinHealth,
    TwinResourceKind,
)


class ORMRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TwinResourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: TwinResourceKind
    environment: str = Field(default="production", max_length=32)
    description: str = Field(default="", max_length=500)
    location: str = Field(default="", max_length=120)
    failure_domain: str = Field(default="default", max_length=120)
    capacity: float = Field(default=100.0, gt=0)
    capacity_unit: str = Field(default="percent", max_length=32)
    baseline_utilization: float = Field(default=35.0, ge=0, le=100)
    current_utilization: float | None = Field(default=None, ge=0, le=100)
    criticality: str = Field(default="medium", max_length=16)
    health: TwinHealth = TwinHealth.healthy
    service_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    is_simulated: bool = False
    attributes: dict = Field(default_factory=dict)


class TwinResourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: TwinResourceKind | None = None
    environment: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=500)
    location: str | None = Field(default=None, max_length=120)
    failure_domain: str | None = Field(default=None, max_length=120)
    capacity: float | None = Field(default=None, gt=0)
    capacity_unit: str | None = Field(default=None, max_length=32)
    baseline_utilization: float | None = Field(default=None, ge=0, le=100)
    current_utilization: float | None = Field(default=None, ge=0, le=100)
    criticality: str | None = Field(default=None, max_length=16)
    health: TwinHealth | None = None
    service_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    is_simulated: bool | None = None
    attributes: dict | None = None


class TwinResourceRead(ORMRead):
    id: uuid.UUID
    name: str
    kind: TwinResourceKind
    environment: str
    description: str
    location: str
    failure_domain: str
    capacity: float
    capacity_unit: str
    baseline_utilization: float
    current_utilization: float | None = None
    criticality: str
    health: TwinHealth
    service_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    is_simulated: bool
    attributes: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class TwinDependencyCreate(BaseModel):
    source_resource_id: uuid.UUID
    target_resource_id: uuid.UUID
    dependency_type: TwinDependencyType = TwinDependencyType.runtime
    description: str = Field(default="", max_length=300)
    is_simulated: bool = False


class TwinDependencyRead(ORMRead):
    id: uuid.UUID
    source_resource_id: uuid.UUID
    target_resource_id: uuid.UUID
    source_name: str | None = None
    target_name: str | None = None
    dependency_type: TwinDependencyType
    description: str
    is_simulated: bool
    created_at: datetime


class SimulationScenarioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    description: str = Field(default="", max_length=600)
    category: SimulationCategory = SimulationCategory.fault
    fault_kind: str = Field(min_length=1, max_length=64)
    target_resource_id: uuid.UUID | None = None
    target_service_id: uuid.UUID | None = None
    parameters: dict = Field(default_factory=dict)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)


class SimulationScenarioRead(ORMRead):
    id: uuid.UUID
    name: str
    description: str
    category: SimulationCategory
    fault_kind: str
    target_resource_id: uuid.UUID | None = None
    target_service_id: uuid.UUID | None = None
    parameters: dict = Field(default_factory=dict)
    seed: int
    created_at: datetime
    updated_at: datetime


class SimulationRunCreate(BaseModel):
    scenario_id: uuid.UUID | None = None
    name: str | None = Field(default=None, max_length=180)
    category: SimulationCategory | None = None
    fault_kind: str | None = Field(default=None, max_length=64)
    target_type: Literal["resource", "service", "failure_domain"] = "resource"
    target_id: str | None = Field(default=None, max_length=64)
    parameters: dict = Field(default_factory=dict)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    save_as_scenario: bool = False


class SimulationRunRead(ORMRead):
    id: uuid.UUID
    scenario_id: uuid.UUID | None = None
    name: str
    category: SimulationCategory
    fault_kind: str
    target_type: str
    target_id: str | None = None
    target_label: str
    parameters: dict = Field(default_factory=dict)
    seed: int
    status: str
    simulated: bool
    mode: str
    result: dict = Field(default_factory=dict)
    assumptions: list = Field(default_factory=list)
    uncertainty: str
    duration_ms: int
    created_by: uuid.UUID | None = None
    created_at: datetime


class WhatIfRequest(BaseModel):
    template: str | None = Field(default=None, max_length=64)
    fault_kind: str | None = Field(default=None, max_length=64)
    target_type: Literal["resource", "service", "failure_domain"] | None = None
    target_id: str | None = Field(default=None, max_length=64)
    parameters: dict = Field(default_factory=dict)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    persist: bool = True


class RemediationActionInput(BaseModel):
    action_type: RemediationActionType
    target_service_id: uuid.UUID | None = None
    target_resource_id: uuid.UUID | None = None
    parameters: dict = Field(default_factory=dict)


class RemediationSimulationRequest(BaseModel):
    plan_ids: list[uuid.UUID] = Field(default_factory=list)
    actions: list[RemediationActionInput] = Field(default_factory=list)
    label: str | None = Field(default=None, max_length=120)
    fault_kind: str = Field(default="dependency_failure", max_length=64)
    target_type: Literal["resource", "service", "failure_domain"] = "service"
    target_id: str | None = Field(default=None, max_length=64)
    parameters: dict = Field(default_factory=dict)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    persist: bool = True


class EvaluationRunRequest(BaseModel):
    suite: str = Field(default="default", max_length=64)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    persist: bool = True


class EvaluationRead(ORMRead):
    id: uuid.UUID
    suite: str
    scenario_key: str
    name: str
    seed: int
    simulated: bool
    production_metrics: bool
    passed: bool
    metrics: dict = Field(default_factory=dict)
    expected: dict = Field(default_factory=dict)
    observed: dict = Field(default_factory=dict)
    created_at: datetime
