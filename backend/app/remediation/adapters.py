"""Remediation action adapters.

Milestone 5 ships simulated adapters only: they validate the action and return a
deterministic simulated result without touching real infrastructure. Real adapters
would implement the same ``execute`` contract and be registered per action type.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

from app.models.enums import RemediationActionType


class ActionAdapter(Protocol):
    name: str

    def execute(self, action: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class SimulatedAdapter:
    """Records what a real adapter would do; never performs I/O."""

    name: str = "simulated"
    simulated: bool = True

    def execute(self, action: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        action_type = str(action["action_type"])
        target = action.get("target_name") or action.get("target_id") or "unknown"
        parameters = action.get("parameters") or {}
        message = _simulated_message(action_type, target, parameters)
        return {
            "simulated": True,
            "adapter": self.name,
            "status": "succeeded",
            "action_type": action_type,
            "target": target,
            "parameters": parameters,
            "message": message,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }


def _simulated_message(action_type: str, target: str, parameters: dict[str, Any]) -> str:
    if action_type == RemediationActionType.restart_service.value:
        return f"Simulated graceful restart of service {target} (drain {parameters.get('drain_seconds', 10)}s)."
    if action_type == RemediationActionType.restart_container.value:
        return f"Simulated restart of container target {target}."
    if action_type == RemediationActionType.scale_service.value:
        return f"Simulated scale of service {target} to {parameters.get('replicas')} replica(s)."
    if action_type == RemediationActionType.clear_temp_cache.value:
        return f"Simulated flush of {parameters.get('scope', 'temporary')} cache '{parameters.get('cache_name')}' for {target}."
    if action_type == RemediationActionType.rotate_service.value:
        return f"Simulated service rotation ({parameters.get('procedure')}) for {target}."
    if action_type == RemediationActionType.restore_config.value:
        return f"Simulated restore of {target} to config version {parameters.get('config_version')}."
    if action_type == RemediationActionType.apply_config_change.value:
        return f"Simulated application of approved change {parameters.get('change_key')} to {target}."
    return f"Simulated action {action_type} on {target}."


def default_adapters() -> dict[str, ActionAdapter]:
    adapter = SimulatedAdapter()
    return {action_type.value: adapter for action_type in RemediationActionType}


ADAPTERS: dict[str, ActionAdapter] = default_adapters()


def get_adapter(action_type: str) -> ActionAdapter:
    return ADAPTERS.get(action_type, SimulatedAdapter())
