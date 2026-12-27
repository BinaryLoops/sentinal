"""Typed connector errors. Every external failure is mapped onto one of these."""

from __future__ import annotations


class ConnectorError(Exception):
    code = "connector_error"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.details = details or {}


class ConnectorAuthError(ConnectorError):
    code = "connector_auth_failed"


class ConnectorRateLimited(ConnectorError):
    code = "connector_rate_limited"

    def __init__(self, message: str, retry_after: float | None = None, **kwargs) -> None:
        super().__init__(message, retryable=True, **kwargs)
        self.retry_after = retry_after


class ConnectorTimeout(ConnectorError):
    code = "connector_timeout"

    def __init__(self, message: str, **kwargs) -> None:
        kwargs.setdefault("retryable", True)
        super().__init__(message, **kwargs)


class ConnectorBadResponse(ConnectorError):
    code = "connector_bad_response"


class ConnectorUnavailable(ConnectorError):
    code = "connector_unavailable"

    def __init__(self, message: str, **kwargs) -> None:
        super().__init__(message, retryable=True, **kwargs)


class CapabilityNotSupported(ConnectorError):
    code = "capability_not_supported"


class ConnectorNotImplemented(ConnectorError):
    code = "connector_not_implemented"


class IntegrationConfigError(Exception):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


class PolicyDeniedError(Exception):
    def __init__(self, message: str, *, reason: str = "policy_denied") -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


class WebhookSignatureError(Exception):
    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason
