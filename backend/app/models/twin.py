import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    SimulationCategory,
    SimulationStatus,
    TwinDependencyType,
    TwinHealth,
    TwinResourceKind,
    str_enum,
)


class TwinResource(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A modelled infrastructure resource in the digital operations twin.

    Resources are linked to the real service/target registry where one exists. Resources
    flagged ``is_simulated`` exist only for sandbox experiments and never represent real infra.
    """

    __tablename__ = "twin_resources"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_twin_resources_org_name"),
        CheckConstraint("capacity > 0", name="twin_resources_capacity_positive"),
        CheckConstraint(
            "baseline_utilization >= 0 AND baseline_utilization <= 100",
            name="twin_resources_utilization_range",
        ),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[TwinResourceKind] = mapped_column(str_enum(TwinResourceKind), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), default="production", nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    failure_domain: Mapped[str] = mapped_column(String(120), default="default", nullable=False, index=True)
    capacity: Mapped[float] = mapped_column(Float, default=100.0, nullable=False)
    capacity_unit: Mapped[str] = mapped_column(String(32), default="percent", nullable=False)
    baseline_utilization: Mapped[float] = mapped_column(Float, default=35.0, nullable=False)
    current_utilization: Mapped[float | None] = mapped_column(Float, nullable=True)
    criticality: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    health: Mapped[TwinHealth] = mapped_column(
        str_enum(TwinHealth), default=TwinHealth.healthy, nullable=False, index=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True, nullable=True
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    incoming: Mapped[list["TwinDependency"]] = relationship(
        foreign_keys="TwinDependency.target_resource_id",
        back_populates="target_resource",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    outgoing: Mapped[list["TwinDependency"]] = relationship(
        foreign_keys="TwinDependency.source_resource_id",
        back_populates="source_resource",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class TwinDependency(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Directed resource edge: ``source`` depends on ``target``."""

    __tablename__ = "twin_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "source_resource_id", "target_resource_id", name="uq_twin_dependencies_pair"
        ),
        CheckConstraint("source_resource_id <> target_resource_id", name="twin_dependency_no_self"),
    )

    source_resource_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("twin_resources.id", ondelete="CASCADE"), index=True, nullable=False
    )
    target_resource_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("twin_resources.id", ondelete="CASCADE"), index=True, nullable=False
    )
    dependency_type: Mapped[TwinDependencyType] = mapped_column(
        str_enum(TwinDependencyType), default=TwinDependencyType.runtime, nullable=False
    )
    description: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source_resource: Mapped["TwinResource"] = relationship(
        foreign_keys=[source_resource_id], back_populates="outgoing"
    )
    target_resource: Mapped["TwinResource"] = relationship(
        foreign_keys=[target_resource_id], back_populates="incoming"
    )


class SimulationScenario(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A saved, reusable sandbox scenario definition."""

    __tablename__ = "simulation_scenarios"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_simulation_scenarios_org_name"),
    )

    name: Mapped[str] = mapped_column(String(140), nullable=False)
    description: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    category: Mapped[SimulationCategory] = mapped_column(
        str_enum(SimulationCategory), default=SimulationCategory.fault, nullable=False
    )
    fault_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    target_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("twin_resources.id", ondelete="SET NULL"), nullable=True
    )
    target_service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    seed: Mapped[int] = mapped_column(Integer, default=42, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SimulationRun(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """One sandbox simulation result. Always simulated; never a production observation."""

    __tablename__ = "simulation_runs"

    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("simulation_scenarios.id", ondelete="SET NULL"), index=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    category: Mapped[SimulationCategory] = mapped_column(
        str_enum(SimulationCategory), default=SimulationCategory.fault, nullable=False, index=True
    )
    fault_kind: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), default="resource", nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    seed: Mapped[int] = mapped_column(Integer, default=42, nullable=False)
    status: Mapped[SimulationStatus] = mapped_column(
        str_enum(SimulationStatus), default=SimulationStatus.completed, nullable=False, index=True
    )
    simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="sandbox", nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    assumptions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    uncertainty: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SimulationEvaluation(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Outcome of one repeatable evaluation scenario. Kept separate from production metrics."""

    __tablename__ = "simulation_evaluations"

    suite: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scenario_key: Mapped[str] = mapped_column(String(96), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, default=42, nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    production_metrics: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    expected: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    observed: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
