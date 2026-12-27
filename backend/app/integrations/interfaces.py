"""Extension points reserved for future SENTINEL phases.

Nothing in this module is wired into runtime behaviour yet. The protocols describe the
boundaries that real telemetry providers (Prometheus, Loki), retrieval-augmented knowledge,
AI investigation agents, MCP-style tool providers and remediation executors should implement
so that the existing monitoring, alerting and incident layers can call them without redesign.
"""

from datetime import datetime
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TelemetryProvider(Protocol):
    """Source of real metrics and logs (for example Prometheus or Loki)."""

    name: str

    async def query_metrics(self, query: str, *, start: datetime, end: datetime) -> list[dict[str, Any]]: ...

    async def query_logs(
        self, query: str, *, start: datetime, end: datetime, limit: int = 100
    ) -> list[dict[str, Any]]: ...


@runtime_checkable
class KnowledgeProvider(Protocol):
    """Retrieval over runbooks, postmortems and documentation (RAG)."""

    name: str

    async def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]: ...


@runtime_checkable
class InvestigationAgent(Protocol):
    """AI investigation step that explains probable root cause for an incident."""

    name: str

    async def investigate(self, context: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class RemediationProvider(Protocol):
    """Proposes and (only with human approval) executes remediation actions."""

    name: str

    async def propose(self, incident_id: str) -> dict[str, Any]: ...

    async def execute(self, action_id: str, *, approved_by: str) -> dict[str, Any]: ...


@runtime_checkable
class ToolProvider(Protocol):
    """A callable tool that an investigation agent may reach through MCP."""

    name: str
    description: str

    async def call(self, arguments: dict[str, Any]) -> dict[str, Any]: ...


PLANNED_SOURCES: list[dict[str, Any]] = [
    {
        "key": "loki",
        "name": "Loki",
        "kind": "logs",
        "status": "planned",
        "detail": "Planned log integration. No Loki instance is connected in this milestone.",
        "simulated": False,
    },
]
