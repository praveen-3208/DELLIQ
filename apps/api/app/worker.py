"""Background worker entrypoint for TMS NDR polling & transactional outbox delivery.

Phase 6.1 Resilience Guarantees:
- Transient loop errors (DB/TMS/unexpected) never permanently terminate either loop
  or cancel the sibling loop's in-flight work.
- Bounded exponential backoff with jitter on consecutive loop failures.
- Cross-platform SIGTERM / SIGINT handler (Windows + Linux safe) sets a shared
  `stop_event` so new work stops while any active TMS dispatch completes TX 3 finalize.
- Dedicated periodic heartbeat ticker writes strictly non-secret JSON metadata
  atomically (`tmp` + `os.replace`) even during slow polls or error backoff.
- Preserves `max_retries=0` on worker TMSClient, strict outbox locking,
  `dispatch_attempt_id`, non-auto-retrying `uncertain_dispatch`, and Human Takeover.

Windows-compatible asyncio CLI:
    python -m app.worker --mode all
    python -m app.worker --mode poll --once
    python -m app.worker --mode outbox --once
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import signal
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.db.session import get_session_factory
from app.logging_config import configure_logging
from app.pii.crypto import PIICryptoService
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker
from app.tms.poller import NdrPoller
from app.tms.rate_limiter import PriorityRateLimiter

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WorkerHeartbeatState:
    """Strictly non-secret runtime liveness metadata for worker health checks."""

    mode: str
    status: str = "starting"
    started_at: str = ""
    last_poll_ok_at: str | None = None
    last_outbox_ok_at: str | None = None
    consecutive_poll_errors: int = 0
    consecutive_outbox_errors: int = 0
    last_error_type: str | None = None
    in_flight_outbox: int = 0

    def to_payload(self) -> dict[str, Any]:
        degraded = (
            self.consecutive_poll_errors >= 3 or self.consecutive_outbox_errors >= 3
        )
        effective_status = (
            "degraded"
            if self.status == "running" and degraded
            else self.status
        )
        return {
            "pid": os.getpid(),
            "mode": self.mode,
            "status": effective_status,
            "started_at": self.started_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "last_poll_ok_at": self.last_poll_ok_at,
            "last_outbox_ok_at": self.last_outbox_ok_at,
            "consecutive_poll_errors": self.consecutive_poll_errors,
            "consecutive_outbox_errors": self.consecutive_outbox_errors,
            "last_error_type": self.last_error_type,
            "in_flight_outbox": self.in_flight_outbox,
        }


def write_heartbeat(path_str: str | None, state: WorkerHeartbeatState) -> None:
    """Atomically write non-secret worker heartbeat JSON without crashing loops."""
    if not path_str or not path_str.strip():
        return
    target = Path(path_str.strip())
    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state.to_payload(), ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".delliq_hb_", suffix=".tmp", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
        os.replace(str(tmp_path), str(target))
        tmp_path = None
    except OSError as exc:
        logger.warning(
            "Unable to write worker heartbeat file",
            extra={"context": {"error_type": type(exc).__name__}},
        )
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def compute_backoff_seconds(
    *,
    base_seconds: float,
    consecutive_errors: int,
    max_backoff_seconds: float,
    rng: Callable[[], float] = random.random,
) -> float:
    """Bounded exponential backoff with jitter (never exceeds max_backoff_seconds)."""
    if consecutive_errors <= 0:
        return max(0.0, base_seconds)
    raw = min(max_backoff_seconds, max(0.1, base_seconds) * (2 ** (consecutive_errors - 1)))
    jitter = 0.8 + 0.2 * max(0.0, min(1.0, rng()))
    return min(max_backoff_seconds, raw * jitter)


async def _sleep_or_stop(stop_event: asyncio.Event, delay_seconds: float) -> bool:
    """Sleep up to delay_seconds, returning True immediately when stop_event is set."""
    if stop_event.is_set():
        return True
    if delay_seconds <= 0:
        return stop_event.is_set()
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay_seconds)
        return True
    except asyncio.TimeoutError:
        return False


def _install_shutdown_signals(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
) -> list[tuple[signal.Signals, Any]]:
    """Install cross-platform SIGINT/SIGTERM handlers safe on Windows & Linux."""
    previous: list[tuple[signal.Signals, Any]] = []
    candidates: list[signal.Signals] = [signal.SIGINT]
    if hasattr(signal, "SIGTERM"):
        candidates.append(signal.SIGTERM)

    def _on_signal(signum: int, _frame: Any) -> None:
        logger.info(
            "Worker shutdown signal received",
            extra={"context": {"signal": signum}},
        )
        loop.call_soon_threadsafe(stop_event.set)

    for sig in candidates:
        try:
            prev = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
            previous.append((sig, prev))
        except (ValueError, OSError):
            # Not main thread (e.g., unit tests running inside worker thread)
            continue
    return previous


def _restore_signals(previous: list[tuple[signal.Signals, Any]]) -> None:
    for sig, handler in previous:
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            continue


async def _run_poll_once(poller: NdrPoller) -> None:
    session_factory = get_session_factory()
    with session_factory() as session:
        summary = await poller.poll_open_ndrs(session)
    logger.info(
        "Completed NDR poll cycle",
        extra={
            "context": {
                "pages_fetched": summary.pages_fetched,
                "events_seen": summary.events_seen,
                "events_created": summary.events_created,
                "events_deduped": summary.events_deduped,
                "error_count": len(summary.errors),
            }
        },
    )


async def _run_outbox_once(
    worker: OutboxWorker,
    batch_size: int,
    *,
    stop_event: asyncio.Event | None = None,
) -> None:
    session_factory = get_session_factory()
    with session_factory() as session:
        summary = await worker.process_batch(
            session, limit=batch_size, stop_event=stop_event
        )

    reconciled = 0
    reconcile_error_type: str | None = None
    if stop_event is None or not stop_event.is_set():
        try:
            with session_factory() as rec_session:
                reconciled = await worker.reconcile_uncertain(
                    rec_session, limit=batch_size, stop_event=stop_event
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            reconcile_error_type = type(exc).__name__
            logger.warning(
                "Uncertain-dispatch reconciliation cycle failed",
                extra={"context": {"error_type": reconcile_error_type}},
            )

    if (
        summary.claimed
        or summary.recovered
        or summary.paused
        or reconciled
        or reconcile_error_type
    ):
        logger.info(
            "Completed outbox batch",
            extra={
                "context": {
                    "claimed": summary.claimed,
                    "succeeded": summary.succeeded,
                    "retried": summary.retried,
                    "paused": summary.paused,
                    "uncertain": summary.uncertain,
                    "needs_ops": summary.needs_ops,
                    "recovered": summary.recovered,
                    "reconciled": reconciled,
                    "reconcile_error_type": reconcile_error_type,
                }
            },
        )


async def _heartbeat_loop(
    stop_event: asyncio.Event,
    heartbeat_path: str | None,
    state: WorkerHeartbeatState,
    interval_seconds: float,
) -> None:
    """Independent ticker ensuring heartbeat freshness during slow polls or backoff."""
    while not stop_event.is_set():
        write_heartbeat(heartbeat_path, state)
        await _sleep_or_stop(stop_event, interval_seconds)


async def _poll_loop(
    poller: NdrPoller,
    stop_event: asyncio.Event,
    state: WorkerHeartbeatState,
    *,
    interval_seconds: float,
    max_backoff_seconds: float,
    heartbeat_path: str | None,
    rng: Callable[[], float] = random.random,
) -> None:
    while not stop_event.is_set():
        try:
            await _run_poll_once(poller)
            state.consecutive_poll_errors = 0
            state.last_poll_ok_at = datetime.now(timezone.utc).isoformat()
            state.last_error_type = None
            write_heartbeat(heartbeat_path, state)
            delay = interval_seconds
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state.consecutive_poll_errors += 1
            state.last_error_type = type(exc).__name__
            delay = compute_backoff_seconds(
                base_seconds=min(interval_seconds, 10.0),
                consecutive_errors=state.consecutive_poll_errors,
                max_backoff_seconds=max_backoff_seconds,
                rng=rng,
            )
            logger.error(
                "NDR poll loop iteration failed; backing off",
                extra={
                    "context": {
                        "error_type": state.last_error_type,
                        "consecutive_errors": state.consecutive_poll_errors,
                        "backoff_seconds": round(delay, 2),
                    }
                },
            )
            write_heartbeat(heartbeat_path, state)

        await _sleep_or_stop(stop_event, delay)


async def _outbox_loop(
    worker: OutboxWorker,
    batch_size: int,
    stop_event: asyncio.Event,
    state: WorkerHeartbeatState,
    *,
    interval_seconds: float,
    max_backoff_seconds: float,
    heartbeat_path: str | None,
    rng: Callable[[], float] = random.random,
) -> None:
    while not stop_event.is_set():
        state.in_flight_outbox = 1
        write_heartbeat(heartbeat_path, state)
        try:
            await _run_outbox_once(worker, batch_size, stop_event=stop_event)
            state.consecutive_outbox_errors = 0
            state.last_outbox_ok_at = datetime.now(timezone.utc).isoformat()
            state.last_error_type = None
            delay = interval_seconds
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state.consecutive_outbox_errors += 1
            state.last_error_type = type(exc).__name__
            delay = compute_backoff_seconds(
                base_seconds=interval_seconds,
                consecutive_errors=state.consecutive_outbox_errors,
                max_backoff_seconds=max_backoff_seconds,
                rng=rng,
            )
            logger.error(
                "Outbox loop iteration failed; backing off",
                extra={
                    "context": {
                        "error_type": state.last_error_type,
                        "consecutive_errors": state.consecutive_outbox_errors,
                        "backoff_seconds": round(delay, 2),
                    }
                },
            )
        finally:
            state.in_flight_outbox = 0
            write_heartbeat(heartbeat_path, state)

        await _sleep_or_stop(stop_event, delay)


async def run_worker(
    *,
    mode: str = "all",
    once: bool = False,
    poll_interval_seconds: float = 120.0,
    outbox_interval_seconds: float = 5.0,
    outbox_batch_size: int = 10,
    stop_event: asyncio.Event | None = None,
    heartbeat_path: str | None = None,
    max_backoff_seconds: float | None = None,
    heartbeat_interval_seconds: float | None = None,
) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    if settings.app_env == "production" and not (settings.tms_api_key or "").strip():
        raise ValueError("Missing required TMS_API_KEY for production background worker.")

    crypto = PIICryptoService(
        encryption_key_b64=settings.pii_encryption_key,
        hmac_key=settings.pii_hmac_key,
    )
    limiter = PriorityRateLimiter(settings.tms_max_requests_per_minute)

    effective_hb_path = (
        heartbeat_path if heartbeat_path is not None else settings.worker_heartbeat_path
    )
    effective_max_backoff = (
        max_backoff_seconds
        if max_backoff_seconds is not None
        else settings.worker_max_backoff_seconds
    )
    effective_hb_interval = (
        heartbeat_interval_seconds
        if heartbeat_interval_seconds is not None
        else settings.worker_heartbeat_interval_seconds
    )

    shutdown_event = stop_event if stop_event is not None else asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signals = _install_shutdown_signals(loop, shutdown_event)

    state = WorkerHeartbeatState(
        mode=mode,
        status="running",
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    write_heartbeat(effective_hb_path, state)

    try:
        async with TMSClient(
            base_url=settings.tms_base_url,
            api_key=settings.tms_api_key,
            rate_limiter=limiter,
            max_retries=0,  # STRICT: single attempt per outbox lease; zero blind retries
        ) as tms_client:
            poller = NdrPoller(tms_client, crypto)
            outbox_worker = OutboxWorker(
                tms_client,
                crypto,
                dispatch_deadline_seconds=settings.outbox_dispatch_deadline_seconds,
                lease_ttl_seconds=settings.outbox_lease_ttl_seconds,
            )

            if once:
                if mode in {"all", "poll"} and not shutdown_event.is_set():
                    await _run_poll_once(poller)
                    state.last_poll_ok_at = datetime.now(timezone.utc).isoformat()
                if mode in {"all", "outbox"} and not shutdown_event.is_set():
                    await _run_outbox_once(
                        outbox_worker, outbox_batch_size, stop_event=shutdown_event
                    )
                    state.last_outbox_ok_at = datetime.now(timezone.utc).isoformat()
                return

            tasks: list[asyncio.Task[None]] = [
                asyncio.create_task(
                    _heartbeat_loop(
                        shutdown_event, effective_hb_path, state, effective_hb_interval
                    ),
                    name="worker-heartbeat",
                )
            ]
            if mode in {"all", "poll"}:
                tasks.append(
                    asyncio.create_task(
                        _poll_loop(
                            poller,
                            shutdown_event,
                            state,
                            interval_seconds=poll_interval_seconds,
                            max_backoff_seconds=effective_max_backoff,
                            heartbeat_path=effective_hb_path,
                        ),
                        name="worker-poll",
                    )
                )
            if mode in {"all", "outbox"}:
                tasks.append(
                    asyncio.create_task(
                        _outbox_loop(
                            outbox_worker,
                            outbox_batch_size,
                            shutdown_event,
                            state,
                            interval_seconds=outbox_interval_seconds,
                            max_backoff_seconds=effective_max_backoff,
                            heartbeat_path=effective_hb_path,
                        ),
                        name="worker-outbox",
                    )
                )

            # Isolated gathering: loop failures are caught inside each loop so a
            # failure in one loop never cancels an in-flight sibling dispatch.
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for task, result in zip(tasks, results):
                if isinstance(result, BaseException) and not isinstance(
                    result, asyncio.CancelledError
                ):
                    logger.error(
                        "Unexpected worker task termination",
                        extra={
                            "context": {
                                "task": task.get_name(),
                                "error_type": type(result).__name__,
                            }
                        },
                    )
    finally:
        state.status = "stopped"
        state.in_flight_outbox = 0
        write_heartbeat(effective_hb_path, state)
        _restore_signals(previous_signals)


def main() -> None:
    parser = argparse.ArgumentParser(description="DELLIQ background worker")
    parser.add_argument(
        "--mode",
        choices=("all", "poll", "outbox"),
        default="all",
        help="Which worker loop(s) to execute.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one cycle and exit (useful for local verification).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=120.0,
        help="Seconds between NDR poll cycles.",
    )
    parser.add_argument(
        "--outbox-interval",
        type=float,
        default=5.0,
        help="Seconds between outbox drain cycles.",
    )
    args = parser.parse_args()

    try:
        asyncio.run(
            run_worker(
                mode=args.mode,
                once=args.once,
                poll_interval_seconds=args.poll_interval,
                outbox_interval_seconds=args.outbox_interval,
            )
        )
    except KeyboardInterrupt:
        logger.info("Worker stopped by KeyboardInterrupt")


if __name__ == "__main__":
    main()
