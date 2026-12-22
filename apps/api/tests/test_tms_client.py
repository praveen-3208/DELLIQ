"""Unit tests for TMSClient (429 Retry-After, 5xx backoff, timeouts, idempotency, safe errors)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from app.tms.client import (
    TMSClient,
    TMSClientError,
    TMSRateLimitError,
    TMSServerError,
    TMSValidationError,
    parse_retry_after,
)
from app.tms.rate_limiter import PriorityRateLimiter


class RecordingSleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        self.now += seconds


def test_parse_retry_after_seconds_and_http_date() -> None:
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after("999") == 120.0
    assert parse_retry_after(None, default=4.0) == 4.0

    future = datetime.now(timezone.utc) + timedelta(seconds=10)
    parsed = parse_retry_after(format_datetime(future, usegmt=True))
    assert 5.0 <= parsed <= 12.0


@pytest.mark.asyncio
async def test_client_handles_429_retry_after_and_succeeds() -> None:
    sleeper = RecordingSleeper()
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "6"})
        return httpx.Response(200, json={"items": [], "next_page": None})

    limiter = PriorityRateLimiter(25, clock=sleeper.clock, sleep=sleeper.sleep)
    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="secret-tms-key",
        rate_limiter=limiter,
        transport=httpx.MockTransport(handler),
        sleep=sleeper.sleep,
        rng=lambda: 0.0,
    ) as client:
        resp = await client.list_ndrs(status="open", page=1, per_page=50)

    assert resp == {"items": [], "next_page": None}
    assert len(calls) == 2
    assert calls[0].headers["Authorization"] == "Bearer secret-tms-key"
    assert calls[0].url.params["per_page"] == "50"
    assert client.metrics.retries_429 == 1
    assert 6.0 in sleeper.delays


@pytest.mark.asyncio
async def test_client_retries_5xx_with_exponential_backoff_and_same_idempotency_key() -> None:
    sleeper = RecordingSleeper()
    seen_keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_keys.append(request.headers.get("Idempotency-Key"))
        if len(seen_keys) <= 2:
            return httpx.Response(503, text="upstream down")
        return httpx.Response(200, json={"ok": True})

    limiter = PriorityRateLimiter(25, clock=sleeper.clock, sleep=sleeper.sleep)
    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="secret-tms-key",
        rate_limiter=limiter,
        base_backoff_seconds=1.0,
        transport=httpx.MockTransport(handler),
        sleep=sleeper.sleep,
        rng=lambda: 0.5,
    ) as client:
        resp = await client.schedule_reattempt(
            "DLV001",
            date="2026-12-23",
            slot="evening",
            note="Customer confirmed",
            idempotency_key="idem-fixed-123",
        )

    assert resp == {"ok": True}
    assert seen_keys == ["idem-fixed-123", "idem-fixed-123", "idem-fixed-123"]
    assert client.metrics.retries_5xx == 2
    assert len(sleeper.delays) == 2
    # Second backoff (2s + jitter) must exceed first (1s + jitter)
    assert sleeper.delays[1] > sleeper.delays[0]


@pytest.mark.asyncio
async def test_client_exhausts_429_and_5xx_and_never_leaks_api_key() -> None:
    sleeper = RecordingSleeper()
    secret = "SUPER_SECRET_TMS_KEY_98765"

    def handler_429(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "2"}, text=secret)

    limiter = PriorityRateLimiter(25, clock=sleeper.clock, sleep=sleeper.sleep)
    async with TMSClient(
        base_url="https://tms.example.test",
        api_key=secret,
        rate_limiter=limiter,
        max_retries=1,
        transport=httpx.MockTransport(handler_429),
        sleep=sleeper.sleep,
    ) as client:
        with pytest.raises(TMSRateLimitError) as exc_info:
            await client.get_shipment("DLV001")
    assert secret not in str(exc_info.value)

    def handler_timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key=secret,
        rate_limiter=PriorityRateLimiter(25, clock=sleeper.clock, sleep=sleeper.sleep),
        max_retries=1,
        transport=httpx.MockTransport(handler_timeout),
        sleep=sleeper.sleep,
        rng=lambda: 0.0,
    ) as client:
        with pytest.raises(TMSServerError) as exc_info2:
            await client.get_shipment("DLV001")
    assert secret not in str(exc_info2.value)
    assert client.metrics.timeouts == 2


@pytest.mark.asyncio
async def test_client_does_not_retry_non_429_4xx_and_requires_idempotency_key() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad date"})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(TMSValidationError, match="Idempotency-Key"):
            await client.switch_to_prepaid("DLV001", idempotency_key="   ")

        with pytest.raises(TMSClientError) as exc_info:
            await client.mark_rto("DLV001", reason="refused", idempotency_key="idem-rto")

    assert exc_info.value.status_code == 400
    assert calls == 1


@pytest.mark.asyncio
async def test_all_five_write_endpoints_match_exact_sandbox_paths() -> None:
    recorded: list[tuple[str, str, dict, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        recorded.append(
            (request.method, request.url.path, body, request.headers.get("Idempotency-Key"))
        )
        return httpx.Response(200, json={"ok": True})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(handler),
    ) as client:
        await client.schedule_reattempt("AWB1", date="2026-12-23", slot="morning", idempotency_key="k1")
        await client.update_address("AWB1", line1="Flat 1", landmark="ATM", city="Pune", pincode="411021", idempotency_key="k2")
        await client.switch_to_prepaid("AWB1", idempotency_key="k3")
        await client.mark_rto("AWB1", reason="not ordered", idempotency_key="k4")
        await client.opt_out_shipment("AWB1", idempotency_key="k5")

    assert [(m, p, k) for m, p, _b, k in recorded] == [
        ("POST", "/v1/shipments/AWB1/reattempt", "k1"),
        ("POST", "/v1/shipments/AWB1/address", "k2"),
        ("POST", "/v1/shipments/AWB1/payment-mode", "k3"),
        ("POST", "/v1/shipments/AWB1/rto", "k4"),
        ("POST", "/v1/shipments/AWB1/opt-out", "k5"),
    ]
    assert recorded[2][2] == {"mode": "prepaid"}
    assert recorded[4][2] == {}
