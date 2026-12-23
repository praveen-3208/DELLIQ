"""Paginated NDR feed poller (mandatory even when webhooks are registered)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.pii.crypto import PIICryptoService
from app.tms.client import TMSClient, TMSError
from app.tms.ingestion import ingest_ndr_event

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PollSummary:
    pages_fetched: int = 0
    events_seen: int = 0
    events_created: int = 0
    events_deduped: int = 0
    errors: list[str] = field(default_factory=list)


def _extract_events(page_payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("items", "ndrs", "events", "data", "results"):
        val = page_payload.get(key)
        if isinstance(val, list):
            return [item for item in val if isinstance(item, dict)]
    return []


def _extract_next_page(page_payload: dict[str, Any], current_page: int) -> int | None:
    if "next_page" in page_payload:
        nxt = page_payload.get("next_page")
        if nxt is None:
            return None
        if isinstance(nxt, int) and nxt > current_page:
            return nxt
        return None
    return None


class NdrPoller:
    """Polls GET /v1/ndr?status=open&page=N&per_page=50 until next_page is null."""

    def __init__(
        self,
        tms_client: TMSClient,
        crypto: PIICryptoService,
        *,
        per_page: int = 50,
        max_pages: int = 200,
    ) -> None:
        if per_page < 1 or per_page > 50:
            raise ValueError("TMS NDR polling per_page must be between 1 and 50.")
        self._tms_client = tms_client
        self._crypto = crypto
        self._per_page = per_page
        self._max_pages = max_pages

    async def poll_open_ndrs(self, session: Session) -> PollSummary:
        """Fetch all open NDR pages and ingest them idempotently."""
        summary = PollSummary()
        page: int | None = 1

        while page is not None and summary.pages_fetched < self._max_pages:
            try:
                payload = await self._tms_client.list_ndrs(
                    status="open",
                    page=page,
                    per_page=self._per_page,
                )
            except TMSError as exc:
                msg = f"page={page}: {exc}"
                summary.errors.append(msg)
                logger.warning("NDR poll stopped early", extra={"context": {"page": page, "error": str(exc)}})
                break

            summary.pages_fetched += 1
            events = _extract_events(payload)
            summary.events_seen += len(events)

            for raw_event in events:
                try:
                    result = ingest_ndr_event(
                        session,
                        self._crypto,
                        raw_event,
                        ingest_source="poll",
                    )
                    if result.created:
                        summary.events_created += 1
                    else:
                        summary.events_deduped += 1
                except Exception as exc:
                    try:
                        session.rollback()
                    except Exception as rb_exc:
                        summary.errors.append(f"rollback_error:{type(rb_exc).__name__}")
                        logger.error(
                            "Failed to rollback NDR poll session; aborting poll cycle",
                            extra={
                                "context": {
                                    "page": page,
                                    "error_type": type(exc).__name__,
                                    "rollback_error_type": type(rb_exc).__name__,
                                }
                            },
                        )
                        raise
                    summary.errors.append(f"ingest_error:{type(exc).__name__}")
                    logger.warning(
                        "Failed to ingest NDR event from poll",
                        extra={"context": {"page": page, "error_type": type(exc).__name__}},
                    )

            page = _extract_next_page(payload, page)

        return summary
