"""Dellivery TMS integration package (gateway, polling, pincode, ingestion, outbox)."""

from app.tms.client import (
    TMSClient,
    TMSClientError,
    TMSClientMetrics,
    TMSError,
    TMSRateLimitError,
    TMSServerError,
    TMSValidationError,
    parse_retry_after,
)
from app.tms.ingestion import IngestResult, TmsNdrPayload, ingest_ndr_event
from app.tms.outbox import (
    OutboxBatchSummary,
    OutboxWorker,
    ResumeOutboxSummary,
    compute_idempotency_key,
    enqueue_writeback,
    has_causal_reconciliation_evidence,
    resume_paused_outbox_rows,
)
from app.tms.pincode import (
    PincodeCheckResult,
    PincodeValidationError,
    PincodeValidator,
    is_valid_pincode_format,
)
from app.tms.poller import NdrPoller, PollSummary
from app.tms.rate_limiter import PriorityRateLimiter, RequestPriority

__all__ = [
    "IngestResult",
    "NdrPoller",
    "OutboxBatchSummary",
    "OutboxWorker",
    "ResumeOutboxSummary",
    "PincodeCheckResult",
    "PincodeValidationError",
    "PincodeValidator",
    "PollSummary",
    "PriorityRateLimiter",
    "RequestPriority",
    "TMSClient",
    "TMSClientError",
    "TMSClientMetrics",
    "TMSError",
    "TMSRateLimitError",
    "TMSServerError",
    "TMSValidationError",
    "TmsNdrPayload",
    "compute_idempotency_key",
    "enqueue_writeback",
    "has_causal_reconciliation_evidence",
    "ingest_ndr_event",
    "is_valid_pincode_format",
    "parse_retry_after",
    "resume_paused_outbox_rows",
]
