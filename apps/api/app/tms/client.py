"""Async client for the Dellivery TMS Sandbox API.

Exact sandbox endpoints (https://d2fx6o52qv8n2b.cloudfront.net):
- GET  /v1/ndr?status=open|closed&page=1&per_page=50  (optional ?awb=)
- GET  /v1/shipments/{awb}
- GET  /v1/pincodes/{pincode}
- POST /v1/shipments/{awb}/reattempt      (Idempotency-Key required)
- POST /v1/shipments/{awb}/address        (Idempotency-Key required)
- POST /v1/shipments/{awb}/payment-mode   (Idempotency-Key required)
- POST /v1/shipments/{awb}/rto            (Idempotency-Key required)
- POST /v1/shipments/{awb}/opt-out        (Idempotency-Key required)
- POST /v1/webhooks                       {"url"}
- POST /v1/sandbox/ndr                    {"reason_code","language","customer_name"}

Safety invariants:
- Every request passes through PriorityRateLimiter (<= 25 rpm default).
- HTTP 429 honors Retry-After and pauses the limiter globally.
- HTTP 5xx / timeouts retry with exponential backoff + jitter (same Idempotency-Key).
- Error messages NEVER expose Bearer tokens, API keys, phones, or addresses.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.tms.rate_limiter import PriorityRateLimiter, RequestPriority


class TMSError(RuntimeError):
    """Base safe error for all TMS integration failures."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class TMSValidationError(TMSError):
    """Raised locally before calling the TMS when caller invariants fail."""


class TMSClientError(TMSError):
    """Raised on non-retryable 4xx responses (excluding 429)."""


class TMSRateLimitError(TMSError):
    """Raised when HTTP 429 retries are exhausted."""

    def __init__(
        self, message: str, *, retry_after: float, status_code: int = 429
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.retry_after = retry_after


class TMSServerError(TMSError):
    """Raised when HTTP 5xx or transport/timeout retries are exhausted."""


@dataclass(slots=True)
class TMSClientMetrics:
    """Lightweight observability counters for TMS gateway health."""

    requests_sent: int = 0
    retries_429: int = 0
    retries_5xx: int = 0
    timeouts: int = 0
    errors_4xx: int = 0


def parse_retry_after(header_value: str | None, *, default: float = 5.0) -> float:
    """Parse Retry-After header (delta seconds or HTTP-date), bounded cleanly."""
    if not header_value:
        return default
    raw = header_value.strip()
    try:
        seconds = float(raw)
        return max(0.1, min(seconds, 120.0))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.1, min(delta, 120.0))
    except (TypeError, ValueError):
        return default


def _backoff_with_jitter(
    attempt: int,
    *,
    base_delay: float,
    max_delay: float,
    rng: Callable[[], float],
) -> float:
    exp_delay = min(max_delay, base_delay * (2**attempt))
    jitter = rng() * min(1.0, exp_delay * 0.5)
    return exp_delay + jitter


def _safe_error_summary(response: httpx.Response) -> str:
    """Return a PII-free, secret-free summary of a non-2xx TMS response."""
    return f"TMS HTTP {response.status_code}"


class TMSClient:
    """Resilient, rate-limited async HTTP client for the Dellivery TMS API."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        rate_limiter: PriorityRateLimiter | None = None,
        timeout: httpx.Timeout | None = None,
        max_retries: int = 4,
        base_backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 16.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        rng: Callable[[], float] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key.strip()
        self.rate_limiter = rate_limiter or PriorityRateLimiter(25)
        self._timeout = timeout or httpx.Timeout(
            connect=5.0, read=15.0, write=15.0, pool=5.0
        )
        self._max_retries = max_retries
        self._base_backoff = base_backoff_seconds
        self._max_backoff = max_backoff_seconds
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.random
        self.metrics = TMSClientMetrics()

        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> TMSClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    def _auth_headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        if not self._api_key:
            raise TMSValidationError("TMS_API_KEY is not configured.")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _require_idempotency_key(self, idempotency_key: str) -> str:
        key = (idempotency_key or "").strip()
        if not key:
            raise TMSValidationError(
                "Idempotency-Key is mandatory for all TMS write operations."
            )
        return key

    async def _request(
        self,
        method: str,
        path: str,
        *,
        priority: RequestPriority,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers = self._auth_headers(idempotency_key=idempotency_key)
        last_retry_after = 5.0

        for attempt in range(self._max_retries + 1):
            await self.rate_limiter.acquire(priority)
            self.metrics.requests_sent += 1

            try:
                response = await self._client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                self.metrics.timeouts += 1
                if attempt >= self._max_retries:
                    raise TMSServerError(
                        f"TMS request timed out after {attempt + 1} attempts: {method} {path}"
                    ) from exc
                self.metrics.retries_5xx += 1
                delay = _backoff_with_jitter(
                    attempt,
                    base_delay=self._base_backoff,
                    max_delay=self._max_backoff,
                    rng=self._rng,
                )
                await self._sleep(delay)
                continue
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    raise TMSServerError(
                        f"TMS transport error after {attempt + 1} attempts: {method} {path}"
                    ) from exc
                self.metrics.retries_5xx += 1
                delay = _backoff_with_jitter(
                    attempt,
                    base_delay=self._base_backoff,
                    max_delay=self._max_backoff,
                    rng=self._rng,
                )
                await self._sleep(delay)
                continue

            status = response.status_code

            if 200 <= status < 300:
                if not response.content:
                    return {}
                try:
                    data = response.json()
                    return data if isinstance(data, dict) else {"data": data}
                except ValueError:
                    raise TMSServerError(
                        f"TMS returned invalid JSON (HTTP {status}) for {method} {path}",
                        status_code=status,
                    )

            if status == 429:
                last_retry_after = parse_retry_after(
                    response.headers.get("Retry-After"),
                    default=_backoff_with_jitter(
                        attempt,
                        base_delay=self._base_backoff,
                        max_delay=self._max_backoff,
                        rng=self._rng,
                    ),
                )
                self.rate_limiter.pause_for(last_retry_after)
                if attempt >= self._max_retries:
                    raise TMSRateLimitError(
                        f"TMS rate limit persisted after {attempt + 1} attempts: {method} {path}",
                        retry_after=last_retry_after,
                    )
                self.metrics.retries_429 += 1
                await self._sleep(last_retry_after)
                continue

            if 500 <= status < 600:
                if attempt >= self._max_retries:
                    raise TMSServerError(
                        f"{_safe_error_summary(response)} persisted after {attempt + 1} attempts: {method} {path}",
                        status_code=status,
                    )
                self.metrics.retries_5xx += 1
                delay = _backoff_with_jitter(
                    attempt,
                    base_delay=self._base_backoff,
                    max_delay=self._max_backoff,
                    rng=self._rng,
                )
                await self._sleep(delay)
                continue

            # Non-retryable 4xx (never blind-retry)
            self.metrics.errors_4xx += 1
            raise TMSClientError(
                f"{_safe_error_summary(response)} for {method} {path}",
                status_code=status,
            )

        raise TMSServerError(f"TMS request exhausted retries: {method} {path}")

    # --- Read Endpoints ---

    async def list_ndrs(
        self,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "status": status,
            "page": page,
            "per_page": per_page,
        }
        if awb:
            params["awb"] = awb
        return await self._request(
            "GET",
            "/v1/ndr",
            priority=RequestPriority.P2_RECONCILE if awb else RequestPriority.P3_POLLING,
            params=params,
        )

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/v1/shipments/{awb}",
            priority=RequestPriority.P2_RECONCILE,
        )

    async def check_pincode(self, pincode: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/v1/pincodes/{pincode}",
            priority=RequestPriority.P1_INTERACTIVE,
        )

    # --- Write Endpoints (Idempotency-Key strictly enforced) ---

    async def schedule_reattempt(
        self,
        awb: str,
        *,
        date: str,
        slot: str,
        note: str = "",
        idempotency_key: str,
    ) -> dict[str, Any]:
        key = self._require_idempotency_key(idempotency_key)
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/reattempt",
            priority=RequestPriority.P1_INTERACTIVE,
            json_body={"date": date, "slot": slot, "note": note},
            idempotency_key=key,
        )

    async def update_address(
        self,
        awb: str,
        *,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        key = self._require_idempotency_key(idempotency_key)
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/address",
            priority=RequestPriority.P1_INTERACTIVE,
            json_body={
                "line1": line1,
                "landmark": landmark,
                "city": city,
                "pincode": pincode,
            },
            idempotency_key=key,
        )

    async def switch_to_prepaid(
        self,
        awb: str,
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        key = self._require_idempotency_key(idempotency_key)
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/payment-mode",
            priority=RequestPriority.P1_INTERACTIVE,
            json_body={"mode": "prepaid"},
            idempotency_key=key,
        )

    async def mark_rto(
        self,
        awb: str,
        *,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        key = self._require_idempotency_key(idempotency_key)
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/rto",
            priority=RequestPriority.P1_INTERACTIVE,
            json_body={"reason": reason},
            idempotency_key=key,
        )

    async def opt_out_shipment(
        self,
        awb: str,
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        key = self._require_idempotency_key(idempotency_key)
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/opt-out",
            priority=RequestPriority.P0_COMPLIANCE,
            json_body={},
            idempotency_key=key,
        )

    # --- Webhook & Sandbox Helpers ---

    async def register_webhook(self, url: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/webhooks",
            priority=RequestPriority.P2_RECONCILE,
            json_body={"url": url},
        )

    async def create_sandbox_ndr(
        self,
        *,
        reason_code: str,
        language: str,
        customer_name: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            priority=RequestPriority.P2_RECONCILE,
            json_body={
                "reason_code": reason_code,
                "language": language,
                "customer_name": customer_name,
            },
        )
