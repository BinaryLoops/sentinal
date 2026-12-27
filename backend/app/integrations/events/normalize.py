"""Normalization of inbound provider payloads into one typed event shape."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.integrations.events.redact import redact, sanitize_text

CATEGORIES = ("deployment", "change", "telemetry", "incident", "alert", "system", "other")


def _dt(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return fallback
    return fallback


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0][:200] if (text or "").strip() else ""


def _base(event_type: str, category: str, summary: str, now: datetime, *, fields: dict | None = None, change: dict | None = None) -> dict:
    return {
        "event_type": event_type[:120],
        "category": category if category in CATEGORIES else "other",
        "summary": sanitize_text(summary, 300),
        "occurred_at": now.isoformat(),
        "fields": fields or {},
        "change": change,
        "resource": "",
    }


def _normalize_github(event: str, payload: dict, config: dict, now: datetime) -> dict:
    repo = str(payload.get("repository", {}).get("full_name") or config.get("repository") or "")
    service = str(config.get("service_name") or repo.split("/")[-1] if repo else config.get("service_name") or "")
    sender = str(payload.get("sender", {}).get("login") or payload.get("pusher", {}).get("name") or "")
    if event == "push":
        commits = payload.get("commits") or []
        head = commits[-1] if commits else {}
        sha = str(payload.get("after") or head.get("id") or "")
        message = _first_line(str(head.get("message") or f"{len(commits)} commit(s) pushed"))
        change = {
            "kind": "push",
            "external_id": f"push:{sha or payload.get('created_at', now.isoformat())}",
            "title": message or f"Push to {payload.get('ref', '')}",
            "environment": "",
            "service_name": service,
            "actor": sender,
            "commit_sha": sha[:80],
            "url": str(head.get("url") or payload.get("compare") or ""),
            "status": "success",
            "occurred_at": _dt(head.get("timestamp") or payload.get("head_commit", {}).get("timestamp"), now).isoformat(),
            "details": {"ref": payload.get("ref", ""), "commits": len(commits), "repository": repo},
        }
        return _base("github.push", "change", f"{sender} pushed {len(commits)} commit(s) to {repo}", now, fields={"repository": repo, "ref": payload.get("ref", "")}, change=change)
    if event in ("deployment", "deployment_status"):
        deployment = payload.get("deployment") or {}
        status_obj = payload.get("deployment_status") or {}
        state = str(status_obj.get("state") or deployment.get("environment", "created") or "created")
        if event == "deployment_status" and state not in ("success", "failure", "error"):
            return _base("github.deployment_status", "deployment", f"Deployment status {state} for {repo}", now, fields={"repository": repo, "state": state})
        dep_id = deployment.get("id")
        env = str(deployment.get("environment") or status_obj.get("environment") or "")
        change = {
            "kind": "deployment",
            "external_id": f"deployment:{dep_id or payload.get('deployment_status', {}).get('id', now.timestamp())}",
            "title": str(status_obj.get("description") or deployment.get("description") or f"Deployment to {env or 'unknown'}"),
            "environment": env,
            "service_name": service,
            "actor": sender or str(deployment.get("creator", {}).get("login") or ""),
            "commit_sha": str(deployment.get("sha") or "")[:80],
            "url": str(status_obj.get("target_url") or status_obj.get("environment_url") or payload.get("deployment", {}).get("url") or ""),
            "status": state,
            "occurred_at": _dt(status_obj.get("updated_at") or status_obj.get("created_at") or deployment.get("updated_at"), now).isoformat(),
            "details": {"repository": repo, "ref": deployment.get("ref", ""), "environment_url": status_obj.get("environment_url", "")},
        }
        return _base(f"github.{event}", "deployment", f"Deployment {state} for {repo} in {env or 'unknown'}", now, fields={"repository": repo, "environment": env}, change=change)
    if event == "release":
        release = payload.get("release") or {}
        change = {
            "kind": "release",
            "external_id": f"release:{release.get('id', now.timestamp())}",
            "title": str(release.get("name") or release.get("tag_name") or "Release"),
            "environment": "production",
            "service_name": service,
            "actor": sender,
            "commit_sha": str(release.get("target_commitish") or "")[:80],
            "url": str(release.get("html_url") or ""),
            "status": "published" if not release.get("draft") else "draft",
            "occurred_at": _dt(release.get("published_at") or release.get("created_at"), now).isoformat(),
            "details": {"repository": repo, "tag": release.get("tag_name", "")},
        }
        return _base("github.release", "change", f"Release {release.get('tag_name', '')} published for {repo}", now, fields={"repository": repo}, change=change)
    if event == "ping":
        return _base("github.ping", "system", f"GitHub webhook configured for {repo or 'repository'}", now, fields={"repository": repo})
    return _base(f"github.{event}", "other", f"GitHub {event} event for {repo}", now, fields={"repository": repo})


def _normalize_gitlab(event: str, payload: dict, config: dict, now: datetime) -> dict:
    project = str((payload.get("project") or {}).get("path_with_namespace") or config.get("project_id") or "")
    service = str(config.get("service_name") or project.split("/")[-1])
    kind = str(payload.get("object_kind") or "")
    actor = str(payload.get("user_name") or payload.get("user_username") or "")
    if kind == "deployment" or event == "Deployment Hook":
        deployable = payload.get("deployable") or {}
        commit = deployable.get("commit") or {}
        env = str(payload.get("environment") or "")
        change = {
            "kind": "deployment",
            "external_id": f"deployment:{payload.get('deployment_id', now.timestamp())}",
            "title": _first_line(str(commit.get("title") or deployable.get("name") or f"Deployment to {env}")) or "Deployment",
            "environment": env,
            "service_name": service,
            "actor": actor,
            "commit_sha": str(commit.get("id") or "")[:80],
            "url": str(payload.get("deployable_url") or ""),
            "status": str(payload.get("status") or "unknown"),
            "occurred_at": _dt(payload.get("finished_at") or payload.get("created_at"), now).isoformat(),
            "details": {"project": project, "ref": payload.get("ref", "")},
        }
        return _base("gitlab.deployment", "deployment", f"Deployment {change['status']} for {project} in {env or 'unknown'}", now, fields={"project": project, "environment": env}, change=change)
    if kind == "push" or event == "Push Hook":
        sha = str(payload.get("after") or "")
        commits = payload.get("commits") or []
        message = _first_line(str((commits[-1] if commits else {}).get("message") or str(payload.get("checkout_sha") or "")))
        change = {
            "kind": "push",
            "external_id": f"push:{sha or now.timestamp()}",
            "title": message or f"Push to {payload.get('ref', '')}",
            "environment": "",
            "service_name": service,
            "actor": actor,
            "commit_sha": sha[:80],
            "url": str(payload.get("project", {}).get("web_url") or ""),
            "status": "success",
            "occurred_at": _dt((commits[-1] if commits else {}).get("timestamp"), now).isoformat(),
            "details": {"project": project, "ref": payload.get("ref", ""), "commits": len(commits)},
        }
        return _base("gitlab.push", "change", f"{actor} pushed {len(commits)} commit(s) to {project}", now, fields={"project": project}, change=change)
    if kind == "release" or event == "Release Hook":
        return _base("gitlab.release", "change", f"Release {payload.get('tag', '')} published for {project}", now, fields={"project": project})
    return _base(f"gitlab.{kind or 'event'}", "other", f"GitLab {kind or event} event for {project}", now, fields={"project": project})


def _normalize_change_payload(payload: dict, config: dict, event_name: str, now: datetime, source: str) -> dict:
    p = payload if isinstance(payload, dict) else {}
    kind = str(p.get("kind") or p.get("event") or p.get("type") or event_name or "change").lower()
    change_kind = "deployment" if "deploy" in kind else "release" if "release" in kind else "change"
    identifier = str(p.get("id") or p.get("external_id") or p.get("delivery_id") or hashlib.sha256(json.dumps(p, sort_keys=True, default=str).encode()).hexdigest()[:32])
    service = str(p.get("service_name") or p.get("service") or config.get("service_name") or "")
    change = {
        "kind": change_kind,
        "external_id": f"{change_kind}:{identifier}",
        "title": _first_line(str(p.get("title") or p.get("message") or f"{change_kind.title()} event")) or "Change event",
        "environment": str(p.get("environment") or ""),
        "service_name": service,
        "actor": str(p.get("actor") or p.get("user") or p.get("deployed_by") or ""),
        "commit_sha": str(p.get("commit_sha") or p.get("commit") or p.get("sha") or "")[:80],
        "url": str(p.get("url") or p.get("link") or ""),
        "status": str(p.get("status") or p.get("state") or "success"),
        "occurred_at": _dt(p.get("occurred_at") or p.get("timestamp") or p.get("created_at"), now).isoformat(),
        "details": {"source": source},
    }
    category = "deployment" if change_kind == "deployment" else "change"
    return _base(f"{source}.{change_kind}", category, change["title"], now, fields={"service_name": service, "environment": change["environment"]}, change=change)


def _normalize_otel(payload: dict, config: dict, now: datetime) -> dict:
    p = payload if isinstance(payload, dict) else {}
    if "resourceMetrics" in p:
        kind = "metrics"
        resources = p.get("resourceMetrics") or []
    elif "resourceLogs" in p:
        kind = "logs"
        resources = p.get("resourceLogs") or []
    else:
        return _base("otel.unknown", "telemetry", "OTLP payload without resourceMetrics or resourceLogs", now)
    services: set[str] = set()
    data_points = 0
    for resource in resources if isinstance(resources, list) else []:
        resource = resource if isinstance(resource, dict) else {}
        for attr in ((resource.get("resource") or {}).get("attributes") or []):
            if isinstance(attr, dict) and attr.get("key") == "service.name":
                value = (attr.get("value") or {}).get("stringValue")
                if value:
                    services.add(str(value))
        if kind == "metrics":
            for scope in resource.get("scopeMetrics") or []:
                for metric in (scope or {}).get("metrics") or []:
                    for point_kind in ("sum", "gauge", "histogram"):
                        points = ((metric or {}).get(point_kind) or {}).get("dataPoints") or []
                        data_points += len(points)
        else:
            for scope in resource.get("scopeLogs") or []:
                data_points += len((scope or {}).get("logRecords") or [])
    default_service = str(config.get("service_name") or "")
    if not services and default_service:
        services.add(default_service)
    return _base(
        f"otel.{kind}",
        "telemetry",
        f"OTLP {kind}: {data_points} data point(s) from {', '.join(sorted(services)) or 'unknown service'}",
        now,
        fields={"services": sorted(services), "data_points": data_points, "kind": kind},
    )


def normalize_inbound(connector_key: str, event_name: str, payload: Any, config: dict, now: datetime) -> dict:
    data = payload if isinstance(payload, dict) else {"value": payload}
    if connector_key == "github":
        return _normalize_github(event_name, data, config, now)
    if connector_key == "gitlab":
        return _normalize_gitlab(event_name, data, config, now)
    if connector_key == "ci_cd":
        return _normalize_change_payload(data, config, event_name, now, str(config.get("source_label") or "ci"))
    if connector_key == "otel_receiver":
        return _normalize_otel(data, config, now)
    if "change" in event_name.lower() or "deploy" in event_name.lower():
        return _normalize_change_payload(data, config, event_name, now, connector_key)
    return _base(
        f"{connector_key}.{event_name or 'event'}",
        str(data.get("category") or "other"),
        str(data.get("summary") or data.get("message") or f"{connector_key} event"),
        now,
        fields={k: v for k, v in data.items() if k in ("service", "service_name", "environment", "severity")},
    )


def safe_payload(payload: Any) -> Any:
    return redact(payload)
