"""Importing this package registers every connector and evaluated catalogue entry."""

from app.integrations.connectors import catalog, cloud, communication, developer, infrastructure, itsm, monitoring  # noqa: F401

__all__ = ["catalog", "cloud", "communication", "developer", "infrastructure", "itsm", "monitoring"]
