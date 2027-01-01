"""Idempotent replay for the six mutating MCP tools.

Scope is (principal, tool, idempotency_key). The request hash is SHA-256 over
the canonical JSON of the tool name and arguments (keys sorted, no insignificant
whitespace, UTF-8), matching api-contract.md section 1.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..db.models import IdempotencyRecord
from ..errors import ApiError


def request_hash(tool_name: str, arguments: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"tool": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def lookup(
    session: Session,
    *,
    principal_id: Any,
    tool_name: str,
    idempotency_key: str,
    hash_value: str,
    now: datetime,
) -> dict[str, Any] | None:
    """Return the stored response for an exact replay, None when the key is fresh."""
    record = session.get(IdempotencyRecord, (principal_id, tool_name, idempotency_key))
    if record is None or record.expires_at <= now:
        return None
    if record.request_hash != hash_value:
        raise ApiError("idempotency_conflict")
    return record.response_body


def store(
    session: Session,
    *,
    principal_id: Any,
    tool_name: str,
    idempotency_key: str,
    hash_value: str,
    response_body: dict[str, Any],
    retention_hours: int,
    now: datetime,
) -> None:
    session.add(
        IdempotencyRecord(
            principal_id=principal_id,
            tool_name=tool_name,
            idempotency_key=idempotency_key,
            request_hash=hash_value,
            response_status=200,
            response_body=response_body,
            expires_at=now + timedelta(hours=retention_hours),
        )
    )
