"""Priority-aware sliding-window rate limiter for the Dellivery TMS Gateway.

Enforces a hard ceiling (default <= 25 requests/minute, under the TMS 30 rpm cap)
with priority lanes so critical compliance/interactive calls jump ahead of
background NDR polling, and pauses cleanly on HTTP 429 `Retry-After`.
"""

from __future__ import annotations

import asyncio
import heapq
import time
from collections import deque
from collections.abc import Awaitable, Callable
from enum import IntEnum
from itertools import count


class RequestPriority(IntEnum):
    """Lower numeric value = higher priority."""

    P0_COMPLIANCE = 0   # opt-out
    P1_INTERACTIVE = 1  # pincode checks & confirmed TMS writes
    P2_RECONCILE = 2    # shipment timeline lookups
    P3_POLLING = 3      # background NDR feed sync


class PriorityRateLimiter:
    """Async sliding-window rate limiter safe for single-worker deployments."""

    def __init__(
        self,
        max_requests_per_minute: int = 25,
        *,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if max_requests_per_minute < 1 or max_requests_per_minute > 30:
            raise ValueError(
                "max_requests_per_minute must be between 1 and 30 (TMS hard cap)."
            )
        self.max_requests = max_requests_per_minute
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep

        self._timestamps: deque[float] = deque()
        self._paused_until: float = 0.0
        self._waiters: list[tuple[int, int, asyncio.Event]] = []
        self._seq = count()
        self._lock = asyncio.Lock()

    def pause_for(self, seconds: float) -> None:
        """Pause all outbound acquisitions for at least `seconds` (e.g., on 429)."""
        if seconds <= 0:
            return
        target = self._clock() + seconds
        if target > self._paused_until:
            self._paused_until = target

    def available_tokens(self) -> int:
        """Return currently available request slots inside the sliding window."""
        now = self._clock()
        self._prune(now)
        if now < self._paused_until:
            return 0
        return max(0, self.max_requests - len(self._timestamps))

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

    def _wait_time(self, now: float) -> float:
        self._prune(now)
        pause_wait = max(0.0, self._paused_until - now)
        if len(self._timestamps) < self.max_requests:
            return pause_wait
        oldest = self._timestamps[0]
        window_wait = max(0.0, (oldest + self.window_seconds) - now)
        return max(pause_wait, window_wait)

    async def acquire(
        self, priority: RequestPriority = RequestPriority.P3_POLLING
    ) -> None:
        """Wait until a rate-limit slot is available according to priority."""
        event = asyncio.Event()
        ticket = (int(priority), next(self._seq), event)

        async with self._lock:
            heapq.heappush(self._waiters, ticket)

        try:
            while True:
                async with self._lock:
                    if not self._waiters:
                        return
                    is_head = self._waiters[0][2] is event
                    if not is_head:
                        wait_for = None
                    else:
                        now = self._clock()
                        wait_for = self._wait_time(now)
                        if wait_for <= 0.0:
                            heapq.heappop(self._waiters)
                            self._timestamps.append(now)
                            if self._waiters:
                                self._waiters[0][2].set()
                            return

                if wait_for is None:
                    event.clear()
                    await event.wait()
                else:
                    await self._sleep(wait_for)
        except BaseException:
            async with self._lock:
                self._waiters = [w for w in self._waiters if w[2] is not event]
                heapq.heapify(self._waiters)
                if self._waiters:
                    self._waiters[0][2].set()
            raise
