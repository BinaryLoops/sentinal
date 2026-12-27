"""Connector HTTP client: per-connection token-bucket rate limiting, bounded retries, typed errors.

Rate limits are enforced in-process before each outbound call. Retries apply only to
transport failures, 429 and 5xx responses, with exponential backoff bounded by Retry-After.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass

import httpx

from app.integrations.framework.errors import (
    ConnectorAuthError,
    ConnectorBadResponse,
    ConnectorError,
    ConnectorRateLimited,
    ConnectorTimeout,
    ConnectorUnavailable,
)

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


class TokenBucket:
    def __init__(self, rate: float, burst: int, clock=time.monotonic) -> None:
        self.rate = max(rate, 0.01)
        self.capacity = float(max(burst, 1))
        self.tokens = self.capacity
        self._clock = clock
        self._updated = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(now - self._updated, 0.0)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._updated = now

    def try_acquire(self) -> float:
        """Return 0 when a token was taken, otherwise the seconds to wait."""
        with self._lock:
            self._refill()
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return 0.0
            return (1.0 - self.tokens) / self.rate

    def reserve(self) -> float:
        """Take a token (allowing debt) and return seconds until it is available."""
        with self._lock:
            self._refill()
            self.tokens -= 1.0
            if self.tokens >= 0:
                return 0.0
            return (-self.tokens) / self.rate


class RateLimiterRegistry:
    def __init__(self) -> None:
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def bucket(self, key: str, rate: float, burst: int) -> TokenBucket:
        with self._lock:
            current = self._buckets.get(key)
            if current is None or current.rate != max(rate, 0.01) or current.capacity != float(max(burst, 1)):
                current = TokenBucket(rate, burst)
                self._buckets[key] = current
            return current

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiters = RateLimiterRegistry()


@dataclass
class ConnectorResponse:
    status_code: int
    headers: dict[str, str]
    body: object
    text: str
    elapsed_ms: int
    attempts: int

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self) -> object:
        return self.body


class ConnectorHttpClient:
    def __init__(
        self,
        *,
        bucket_key: str,
        base_url: str = "",
        rate_per_second: float = 5.0,
        burst: int = 5,
        max_retries: int = 2,
        base_delay: float = 0.25,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        verify: bool | object = True,
        sleep=asyncio.sleep,
    ) -> None:
        self._bucket = rate_limiters.bucket(bucket_key, rate_per_second, burst)
        self._max_retries = max(int(max_retries), 0)
        self._base_delay = max(float(base_delay), 0.0)
        self._timeout = timeout
        self._sleep = sleep
        self._transport = transport
        self._verify = verify
        self._base_url = base_url.rstrip("/")

    def _url(self, url: str) -> str:
        if url.startswith("http://") or url.startswith("https://"):
            return url
        if self._base_url:
            return f"{self._base_url}/{url.lstrip('/')}"
        return url

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if not value:
            return None
        try:
            return max(float(value), 0.0)
        except ValueError:
            return None

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict | None = None,
        json: object | None = None,
        data: dict | None = None,
        content: bytes | str | None = None,
        files: dict | None = None,
        raise_for_status: bool = True,
    ) -> ConnectorResponse:
        wait = self._bucket.reserve()
        if wait > 0:
            await self._sleep(min(wait, 30.0))
        attempts = 0
        last_error: ConnectorError | None = None
        full_url = self._url(url)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout),
            transport=self._transport,
            verify=self._verify,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            while attempts <= self._max_retries:
                attempts += 1
                started = time.monotonic()
                try:
                    response = await client.request(
                        method,
                        full_url,
                        headers=headers,
                        params=params,
                        json=json,
                        data=data,
                        content=content,
                        files=files,
                    )
                except httpx.TimeoutException as exc:
                    last_error = ConnectorTimeout(f"Request timed out after {self._timeout:g}s")
                    last_error.__cause__ = exc
                    if attempts > self._max_retries:
                        raise last_error from exc
                except httpx.HTTPError as exc:
                    last_error = ConnectorUnavailable("Unable to reach the external service")
                    last_error.__cause__ = exc
                    if attempts > self._max_retries:
                        raise last_error from exc
                else:
                    elapsed_ms = int((time.monotonic() - started) * 1000)
                    status = response.status_code
                    if status in RETRYABLE_STATUSES and attempts <= self._max_retries:
                        delay = self._backoff(attempts, self._retry_after(response))
                        last_error = (
                            ConnectorRateLimited(
                                "External service rate limit reached",
                                retry_after=self._retry_after(response),
                                status_code=status,
                            )
                            if status == 429
                            else ConnectorUnavailable(
                                f"External service returned HTTP {status}", status_code=status
                            )
                        )
                        await self._sleep(delay)
                        continue
                    if status in (401, 403):
                        raise ConnectorAuthError(
                            "Authentication was rejected by the external service",
                            status_code=status,
                            details={"status": status},
                        )
                    if raise_for_status and not response.is_success:
                        retryable = status in RETRYABLE_STATUSES
                        if status == 429:
                            error: ConnectorError = ConnectorRateLimited(
                                "External service rate limit reached",
                                retry_after=self._retry_after(response),
                                status_code=status,
                            )
                        else:
                            error = ConnectorError(
                                f"External service returned HTTP {status}",
                                retryable=retryable,
                                status_code=status,
                            )
                        raise error
                    body: object = None
                    if response.content:
                        try:
                            body = response.json()
                        except ValueError:
                            body = None
                    return ConnectorResponse(
                        status_code=status,
                        headers={key.lower(): value for key, value in response.headers.items()},
                        body=body,
                        text=response.text if response.content else "",
                        elapsed_ms=elapsed_ms,
                        attempts=attempts,
                    )
                await self._sleep(self._backoff(attempts, None))
        raise last_error or ConnectorUnavailable("Request failed")

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        computed = self._base_delay * (2 ** (attempt - 1))
        if retry_after is not None:
            computed = max(computed, retry_after)
        return min(computed, 30.0)

    async def request_json(self, method: str, url: str, **kwargs) -> object:
        response = await self.request(method, url, **kwargs)
        if response.body is None:
            if not response.text:
                return None
            raise ConnectorBadResponse("External service returned a non-JSON response")
        return response.body
