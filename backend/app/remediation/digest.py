"""Canonical digest of an approved remediation plan.

The digest is recorded when a plan is approved (human or policy) and re-checked
by the execution gateway, so any modification of the approved content after
approval is detected and rejected.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _action_dict(action: Any) -> dict[str, Any]:
    if isinstance(action, dict):
        get = action.get
    else:
        get = lambda key, default=None: getattr(action, key, default)  # noqa: E731
    action_type = get("action_type")
    if hasattr(action_type, "value"):
        action_type = action_type.value
    return {
        "sequence": int(get("sequence") or 0),
        "action_type": str(action_type or ""),
        "target_kind": str(get("target_kind") or ""),
        "target_id": get("target_id"),
        "target_name": str(get("target_name") or ""),
        "target_environment": get("target_environment"),
        "parameters": get("parameters") or {},
        "reversible": bool(get("reversible", True)),
        "data_loss_potential": str(get("data_loss_potential") or "none"),
        "maintenance_required": bool(get("maintenance_required", False)),
    }


def plan_digest(plan: Any, actions: list[Any] | None = None) -> str:
    action_source = actions if actions is not None else list(getattr(plan, "actions", []) or [])
    ordered = sorted((_action_dict(a) for a in action_source), key=lambda a: a["sequence"])
    approved_at = getattr(plan, "approved_at", None)
    decision = getattr(plan, "policy_decision", {}) or {}
    source = getattr(plan, "source", "")
    risk_level = getattr(plan, "risk_level", "")
    payload = {
        "plan_id": str(getattr(plan, "id", "") or ""),
        "incident_id": str(getattr(plan, "incident_id", "") or ""),
        "title": getattr(plan, "title", "") or "",
        "source": getattr(source, "value", source),
        "risk_level": getattr(risk_level, "value", risk_level),
        "risk_score": round(float(getattr(plan, "risk_score", 0.0) or 0.0), 4),
        "actions": ordered,
        "policy_decision": {
            "decision": decision.get("decision"),
            "policy_id": str(decision.get("policy_id")) if decision.get("policy_id") else None,
            "policy_name": decision.get("policy_name"),
        },
        "approved_by": str(getattr(plan, "approved_by", "") or "") or None,
        "approved_at": approved_at.isoformat() if hasattr(approved_at, "isoformat") else approved_at,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
