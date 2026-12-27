"""Connector registry: definitions for implemented connectors and evaluated-only entries."""

from __future__ import annotations

from collections.abc import Iterable

from app.integrations.framework.contracts import Connector, ConnectorDefinition


class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, Connector] = {}
        self._evaluated: dict[str, ConnectorDefinition] = {}

    def register(self, connector: Connector) -> None:
        key = connector.definition.key
        if key in self._connectors:
            raise ValueError(f"Connector {key} is already registered")
        self._connectors[key] = connector

    def register_evaluated(self, definition: ConnectorDefinition) -> None:
        if definition.key in self._connectors or definition.key in self._evaluated:
            raise ValueError(f"Connector {definition.key} is already registered")
        self._evaluated[definition.key] = definition

    def get(self, key: str) -> Connector | None:
        return self._connectors.get(key)

    def require(self, key: str) -> Connector:
        connector = self._connectors.get(key)
        if connector is None:
            raise KeyError(key)
        return connector

    def definition(self, key: str) -> ConnectorDefinition | None:
        connector = self._connectors.get(key)
        if connector is not None:
            return connector.definition
        return self._evaluated.get(key)

    def definitions(self, *, implemented: bool | None = None, category: str | None = None) -> list[ConnectorDefinition]:
        items = [connector.definition for connector in self._connectors.values()]
        items.extend(self._evaluated.values())
        if implemented is not None:
            items = [item for item in items if item.implemented is implemented]
        if category is not None:
            items = [item for item in items if item.category.value == category]
        return sorted(items, key=lambda item: (item.category.value, item.name.lower()))

    def keys(self) -> Iterable[str]:
        return self._connectors.keys()


registry = ConnectorRegistry()
