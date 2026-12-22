"""Background worker entrypoint for TMS NDR polling & transactional outbox delivery.

Windows-compatible asyncio CLI (runs in a separate process using the same codebase):
    python -m app.worker --mode all
    python -m app.worker --mode poll --once
    python -m app.worker --mode outbox --once
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from app.config import get_settings
from app.db.session import get_session_factory
from app.logging_config import configure_logging
from app.pii.crypto import PIICryptoService
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker
from app.tms.poller import NdrPoller
from app.tms.rate_limiter import PriorityRateLimiter

logger = logging.getLogger(__name__)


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


async def _run_outbox_once(worker: OutboxWorker, batch_size: int) -> None:
    session_factory = get_session_factory()
    with session_factory() as session:
        summary = await worker.process_batch(session, limit=batch_size)
        reconciled = await worker.reconcile_uncertain(session, limit=batch_size)
    if summary.claimed or summary.recovered or summary.paused or reconciled:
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
                }
            },
        )


async def run_worker(
    *,
    mode: str = "all",
    once: bool = False,
    poll_interval_seconds: float = 120.0,
    outbox_interval_seconds: float = 5.0,
    outbox_batch_size: int = 10,
) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    crypto = PIICryptoService(
        encryption_key_b64=settings.pii_encryption_key,
        hmac_key=settings.pii_hmac_key,
    )
    limiter = PriorityRateLimiter(settings.tms_max_requests_per_minute)

    async with TMSClient(
        base_url=settings.tms_base_url,
        api_key=settings.tms_api_key,
        rate_limiter=limiter,
        max_retries=0,  # bounded single attempt per outbox lease
    ) as tms_client:
        poller = NdrPoller(tms_client, crypto)
        outbox_worker = OutboxWorker(
            tms_client,
            crypto,
            dispatch_deadline_seconds=settings.outbox_dispatch_deadline_seconds,
            lease_ttl_seconds=settings.outbox_lease_ttl_seconds,
        )

        if once:
            if mode in {"all", "poll"}:
                await _run_poll_once(poller)
            if mode in {"all", "outbox"}:
                await _run_outbox_once(outbox_worker, outbox_batch_size)
            return

        async def poll_loop() -> None:
            while True:
                await _run_poll_once(poller)
                await asyncio.sleep(poll_interval_seconds)

        async def outbox_loop() -> None:
            while True:
                await _run_outbox_once(outbox_worker, outbox_batch_size)
                await asyncio.sleep(outbox_interval_seconds)

        tasks = []
        if mode in {"all", "poll"}:
            tasks.append(asyncio.create_task(poll_loop()))
        if mode in {"all", "outbox"}:
            tasks.append(asyncio.create_task(outbox_loop()))

        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()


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
