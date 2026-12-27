"""Typed, restricted infrastructure adapters for the execution gateway.

Each adapter exposes a fixed set of allowlisted operations mapped from the
remediation action catalog. Callers never pass paths, methods or commands: the
operation name selects a hard-coded request shape and the parameters are
filtered to a typed schema before anything leaves the process.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import InfrastructureAdapterType, RemediationActionType
from app.models.execution import InfrastructureBinding
from app.remediation.adapters import SimulatedAdapter

HTTP_BASE_TIMEOUT = 10.0
HTTP_OPERATION_TIMEOUT = 60.0
CONTAINER_REF_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")

ACTION_TO_HTTP_OP: dict[str, str] = {
    RemediationActionType.restart_service.value: "restart",
    RemediationActionType.scale_service.value: "scale",
    RemediationActionType.clear_temp_cache.value: "flush_cache",
    RemediationActionType.rotate_service.value: "rotate",
    RemediationActionType.restore_config.value: "restore_config",
    RemediationActionType.apply_config_change.value: "apply_config",
}
HTTP_SUPPORTED_OPS = tuple(ACTION_TO_HTTP_OP.values())
DOCKER_SUPPORTED_OPS = ("restart_container",)
SUPPORTED_OPS_BY_ADAPTER: dict[str, tuple[str, ...]] = {
    InfrastructureAdapterType.http_service.value: HTTP_SUPPORTED_OPS,
    InfrastructureAdapterType.docker_engine.value: DOCKER_SUPPORTED_OPS,
}


class AdapterError(Exception):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        timed_out: bool = False,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.timed_out = timed_out
        self.status_code = status_code
        self.details = details or {}


@dataclass
class AdapterResult:
    ok: bool
    adapter: str
    operation: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    status_code: int | None = None
    duration_ms: int = 0
    simulated: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "adapter": self.adapter,
            "operation": self.operation,
            "message": self.message,
            "data": self.data,
            "status_code": self.status_code,
            "duration_ms": self.duration_ms,
            "simulated": self.simulated,
        }


def operation_for_action(action_type: str) -> str | None:
    if action_type == RemediationActionType.restart_container.value:
        return "restart_container"
    return ACTION_TO_HTTP_OP.get(action_type)


def allowed_operations_for_binding(binding: InfrastructureBinding) -> list[str]:
    defaults = list(SUPPORTED_OPS_BY_ADAPTER.get(binding.adapter_type.value, ()))
    configured = [str(op) for op in (binding.allowed_operations or [])]
    if not configured:
        return defaults
    return [op for op in configured if op in defaults]


def validate_endpoint_url(adapter_type: InfrastructureAdapterType | str, url: str) -> str:
    value = (url or "").strip()
    if not value:
        raise ValueError("endpoint_url is required")
    if adapter_type == InfrastructureAdapterType.docker_engine.value or adapter_type == InfrastructureAdapterType.docker_engine:
        if value.startswith("unix://"):
            path = value[len("unix://") :]
            if not path.startswith("/") or ".." in path:
                raise ValueError("unix:// endpoint_url must reference an absolute socket path")
            return value
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("docker_engine endpoint_url must be unix:///path.sock or http(s)://host:port")
        if parsed.username or parsed.password or parsed.path not in ("", "/"):
            raise ValueError("docker_engine endpoint_url must not contain credentials or a path")
        return value.rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("http_service endpoint_url must be an http(s) URL with a host")
    if parsed.username or parsed.password:
        raise ValueError("endpoint_url must not embed credentials; use token_env instead")
    if parsed.query or parsed.fragment:
        raise ValueError("endpoint_url must not contain a query string or fragment")
    return value.rstrip("/")


def _client(binding: InfrastructureBinding, timeout: float) -> httpx.Client:
    headers = {"Accept": "application/json"}
    if binding.token_env:
        token = os.environ.get(binding.token_env)
        if token:
            headers["Authorization"] = f"Bearer {token}"
    if binding.adapter_type == InfrastructureAdapterType.docker_engine:
        url = binding.endpoint_url
        if url.startswith("unix://"):
            transport = httpx.HTTPTransport(uds=url[len("unix://") :], timeout=timeout)
            return httpx.Client(
                transport=transport,
                base_url="http://docker-engine",
                headers=headers,
                timeout=timeout,
                trust_env=False,
                follow_redirects=False,
            )
        return httpx.Client(
            base_url=url.rstrip("/"),
            headers=headers,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        )
    return httpx.Client(
        base_url=binding.endpoint_url.rstrip("/"),
        headers=headers,
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
    )


def _typed_parameters(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """Filter action parameters down to the typed schema of one operation."""
    params = parameters or {}
    if operation == "restart":
        return {
            "graceful": bool(params.get("graceful", True)),
            "drain_seconds": int(params.get("drain_seconds", 10)),
        }
    if operation == "scale":
        return {"replicas": int(params["replicas"])}
    if operation == "flush_cache":
        return {"cache_name": str(params["cache_name"]), "scope": str(params["scope"])}
    if operation == "rotate":
        return {"procedure": str(params["procedure"])}
    if operation in ("restore_config", "apply_config"):
        out: dict[str, Any] = {}
        if operation == "restore_config":
            out["config_version"] = str(params["config_version"])
        else:
            out["change_key"] = str(params["change_key"])
            if params.get("config_version") is not None:
                out["config_version"] = str(params["config_version"])
        return out
    if operation == "restart_container":
        return {"timeout_seconds": int(params.get("timeout_seconds", 60))}
    raise AdapterError(f"Unsupported operation '{operation}'")


def _container_ref(binding: InfrastructureBinding, target_id: str | None) -> str:
    ref = binding.resource_ref or target_id or ""
    if not CONTAINER_REF_RE.fullmatch(ref):
        raise AdapterError(
            "Container reference must be a plain container name or id (letters, digits, '_', '.', '-')."
        )
    return ref


def _decode(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


def _request_error(exc: httpx.HTTPError) -> AdapterError:
    if isinstance(exc, httpx.TimeoutException):
        return AdapterError(f"Adapter request timed out: {exc}", retryable=True, timed_out=True)
    return AdapterError(f"Adapter request failed: {exc}", retryable=True)


def execute(
    binding: InfrastructureBinding | None,
    action_type: str,
    target: dict[str, Any],
    parameters: dict[str, Any],
    idempotency_key: str,
) -> AdapterResult:
    """Run one allowlisted operation through the binding's typed adapter.

    Without a binding the simulated adapter is used: no infrastructure is touched
    and the result is explicitly marked ``simulated``.
    """
    if binding is None:
        return _execute_simulated(action_type, target, parameters)

    op = operation_for_action(action_type)
    if op is None:
        raise AdapterError(f"Action type '{action_type}' has no allowlisted adapter operation.")
    allowed = allowed_operations_for_binding(binding)
    if op not in allowed:
        raise AdapterError(f"Operation '{op}' is not allowlisted on binding '{binding.name}'.")
    typed = _typed_parameters(op, parameters)
    started = time.perf_counter()

    if binding.adapter_type == InfrastructureAdapterType.docker_engine:
        return _docker_restart(binding, target, typed, idempotency_key, started)
    return _http_operation(binding, op, typed, idempotency_key, started)


def _execute_simulated(action_type: str, target: dict[str, Any], parameters: dict[str, Any]) -> AdapterResult:
    result = SimulatedAdapter().execute(
        {
            "action_type": action_type,
            "target_name": target.get("name") or target.get("id"),
            "target_id": target.get("id"),
            "parameters": parameters,
        }
    )
    return AdapterResult(
        ok=True,
        adapter="simulated",
        operation=operation_for_action(action_type) or action_type,
        message=str(result.get("message", "Simulated action.")),
        data={"simulated": True, "action_type": action_type, "parameters": parameters},
        duration_ms=int(round(float(result.get("duration_ms", 0)))),
        simulated=True,
    )


def _http_operation(
    binding: InfrastructureBinding,
    op: str,
    typed: dict[str, Any],
    idempotency_key: str,
    started: float,
) -> AdapterResult:
    path = f"/_sentinel/ops/{op}"
    payload = {"operation": op, "parameters": typed, "idempotency_key": idempotency_key}
    try:
        with _client(binding, HTTP_OPERATION_TIMEOUT) as client:
            response = client.post(path, json=payload, headers={"Idempotency-Key": idempotency_key})
    except httpx.HTTPError as exc:
        raise _request_error(exc) from exc
    duration = int((time.perf_counter() - started) * 1000)
    body = _decode(response)
    if not response.is_success:
        raise AdapterError(
            str(body.get("error") or body.get("detail") or f"HTTP service operation failed with status {response.status_code}"),
            retryable=response.status_code >= 500 or response.status_code == 429,
            status_code=response.status_code,
            details={"body": body},
        )
    if body.get("ok") is False:
        raise AdapterError(
            str(body.get("error") or "HTTP service reported the operation did not succeed."),
            status_code=response.status_code,
            details={"body": body},
        )
    return AdapterResult(
        ok=True,
        adapter=binding.adapter_type.value,
        operation=op,
        message=str(body.get("message") or f"Executed '{op}' on {binding.name}."),
        data=body or {"ok": True},
        status_code=response.status_code,
        duration_ms=duration,
        simulated=False,
    )


def _docker_restart(
    binding: InfrastructureBinding,
    target: dict[str, Any],
    typed: dict[str, Any],
    idempotency_key: str,
    started: float,
) -> AdapterResult:
    ref = _container_ref(binding, target.get("id"))
    timeout_seconds = max(5, min(300, int(typed.get("timeout_seconds", 60))))
    try:
        with _client(binding, max(HTTP_OPERATION_TIMEOUT, timeout_seconds + 10)) as client:
            response = client.post(f"/containers/{ref}/restart", params={"t": str(timeout_seconds)})
    except httpx.HTTPError as exc:
        raise _request_error(exc) from exc
    duration = int((time.perf_counter() - started) * 1000)
    if not response.is_success:
        body = _decode(response)
        raise AdapterError(
            str(body.get("message") or f"Docker Engine restart failed with status {response.status_code}"),
            retryable=response.status_code >= 500 or response.status_code == 429,
            status_code=response.status_code,
            details={"body": body},
        )
    return AdapterResult(
        ok=True,
        adapter=binding.adapter_type.value,
        operation="restart_container",
        message=f"Docker Engine accepted restart of container '{ref}'.",
        data={"container": ref, "status_code": response.status_code, "idempotency_key": idempotency_key},
        status_code=response.status_code,
        duration_ms=duration,
        simulated=False,
    )


def read_state(binding: InfrastructureBinding | None, target: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read the current observable resource state from a binding; never mutates."""
    if binding is None:
        return {"simulated": True, "observed": False}
    target = target or {}
    try:
        with _client(binding, HTTP_BASE_TIMEOUT) as client:
            if binding.adapter_type == InfrastructureAdapterType.docker_engine:
                ref = _container_ref(binding, target.get("id"))
                response = client.get(f"/containers/{ref}/json")
                if response.status_code == 404:
                    return {"available": False, "error": f"container '{ref}' not found"}
                if not response.is_success:
                    return {"available": False, "error": f"docker state read returned {response.status_code}"}
                body = _decode(response)
                state = body.get("State") if isinstance(body.get("State"), dict) else {}
                config = body.get("Config") if isinstance(body.get("Config"), dict) else {}
                return {
                    "available": True,
                    "status": str(state.get("Status") or "unknown"),
                    "running": bool(state.get("Running")),
                    "restart_count": int(body.get("RestartCount") or 0),
                    "image": str(config.get("Image") or ""),
                    "container": ref,
                }
            response = client.get(binding.state_path)
            if response.status_code == 404:
                return {"available": True, "state_path": binding.state_path, "supported": False}
            if not response.is_success:
                return {"available": False, "error": f"state read returned {response.status_code}"}
            body = _decode(response)
            body.setdefault("available", True)
            return body
    except (httpx.HTTPError, AdapterError) as exc:
        return {"available": False, "error": str(exc)}


def health_check(binding: InfrastructureBinding | None) -> dict[str, Any]:
    """Probe the binding's fixed health endpoint."""
    if binding is None:
        return {"checked": False, "healthy": None, "simulated": True}
    try:
        with _client(binding, HTTP_BASE_TIMEOUT) as client:
            if binding.adapter_type == InfrastructureAdapterType.docker_engine:
                state = read_state(binding, {})
                running = bool(state.get("running"))
                return {"checked": state.get("available", False), "healthy": running, "status": "running" if running else "not_running"}
            response = client.get(binding.health_path)
            body = _decode(response)
            return {
                "checked": True,
                "healthy": response.is_success,
                "status_code": response.status_code,
                "status": str(body.get("status") or ("healthy" if response.is_success else "unhealthy")),
            }
    except (httpx.HTTPError, AdapterError) as exc:
        return {"checked": True, "healthy": False, "status": "unreachable", "error": str(exc)}


def resolve_binding(
    db: Session,
    action_type: str,
    target_kind: str,
    target_id: str | None,
    *,
    strict: bool = True,
) -> InfrastructureBinding | None:
    """Pick the enabled binding for a target.

    ``strict`` raises when a matching binding exists but does not allow the
    required operation, or when the target is a container without a binding
    (containers can never be executed by the simulated adapter).
    """
    op = operation_for_action(action_type)
    bindings = list(db.scalars(select(InfrastructureBinding).where(InfrastructureBinding.enabled.is_(True))))
    match: InfrastructureBinding | None = None
    if target_kind == "service" and op in HTTP_SUPPORTED_OPS:
        service_uuid: uuid.UUID | None = None
        if target_id:
            try:
                service_uuid = uuid.UUID(str(target_id))
            except ValueError:
                service_uuid = None
        for binding in bindings:
            if binding.adapter_type != InfrastructureAdapterType.http_service:
                continue
            if service_uuid is not None and binding.service_id == service_uuid:
                match = binding
                break
            if target_id and binding.target_id == str(target_id):
                match = binding
                break
    elif target_kind == "container" and op == "restart_container":
        for binding in bindings:
            if binding.adapter_type != InfrastructureAdapterType.docker_engine:
                continue
            if target_id and binding.target_id == str(target_id):
                match = binding
                break
            if target_id and binding.resource_ref == str(target_id):
                match = binding
                break
    if match is None:
        if strict and target_kind == "container":
            raise AdapterError("No enabled docker_engine binding is registered for this container target.")
        return None
    if strict and op is not None and op not in allowed_operations_for_binding(match):
        raise AdapterError(f"Operation '{op}' is not allowlisted on binding '{match.name}'.")
    return match
