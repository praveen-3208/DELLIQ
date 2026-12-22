"""Unit tests for PriorityRateLimiter (<=25 rpm, priority lanes, 429 pause)."""

from __future__ import annotations

import asyncio

import pytest

from app.tms.rate_limiter import PriorityRateLimiter, RequestPriority


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.mark.asyncio
async def test_rate_limiter_enforces_25_rpm_cap() -> None:
    clock = FakeClock()
    limiter = PriorityRateLimiter(25, clock=clock, sleep=clock.sleep)

    for _ in range(25):
        await limiter.acquire(RequestPriority.P3_POLLING)
    assert clock.sleeps == []
    assert limiter.available_tokens() == 0

    # 26th call within the same 60s window must wait ~60s
    await limiter.acquire(RequestPriority.P3_POLLING)
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(60.0)


def test_rate_limiter_rejects_over_tms_hard_limit() -> None:
    with pytest.raises(ValueError, match="30"):
        PriorityRateLimiter(31)
    with pytest.raises(ValueError, match="1 and 30"):
        PriorityRateLimiter(0)


@pytest.mark.asyncio
async def test_rate_limiter_pause_for_retry_after() -> None:
    clock = FakeClock()
    limiter = PriorityRateLimiter(25, clock=clock, sleep=clock.sleep)
    limiter.pause_for(7.5)
    assert limiter.available_tokens() == 0

    await limiter.acquire(RequestPriority.P1_INTERACTIVE)
    assert clock.sleeps == [pytest.approx(7.5)]


@pytest.mark.asyncio
async def test_priority_ordering_p0_before_p1_before_p3() -> None:
    clock = FakeClock()
    gate = asyncio.Event()

    async def gated_sleep(seconds: float) -> None:
        await gate.wait()
        clock.sleeps.append(seconds)
        clock.now += seconds

    limiter = PriorityRateLimiter(1, clock=clock, sleep=gated_sleep)
    await limiter.acquire(RequestPriority.P3_POLLING)  # exhaust single slot

    order: list[str] = []

    async def worker(name: str, prio: RequestPriority) -> None:
        await limiter.acquire(prio)
        order.append(name)

    t_poll = asyncio.create_task(worker("poll", RequestPriority.P3_POLLING))
    await asyncio.sleep(0)
    t_write = asyncio.create_task(worker("write", RequestPriority.P1_INTERACTIVE))
    await asyncio.sleep(0)
    t_optout = asyncio.create_task(worker("optout", RequestPriority.P0_COMPLIANCE))
    await asyncio.sleep(0)

    # Now all 3 tasks are queued; advance time so the head (P0_COMPLIANCE) runs first
    gate.set()
    await asyncio.gather(t_poll, t_write, t_optout)
    assert order == ["optout", "write", "poll"]
