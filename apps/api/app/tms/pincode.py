"""Pincode format validation and TMS serviceability verification.

Must be called BEFORE any address update is enqueued or written to the TMS.
Rejects truncated pincodes (e.g. 5-digit `41102`, `11001`, `40002`), non-numeric
values, and unserviceable pincodes returned by GET /v1/pincodes/{pincode}.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.tms.client import TMSClient, TMSClientError, TMSError

_SIX_DIGIT_PINCODE_RE = re.compile(r"^[1-9]\d{5}$")


class PincodeValidationError(ValueError):
    """Raised when a pincode fails format validation or TMS serviceability."""

    def __init__(self, message: str, *, reason: str, pincode: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.pincode = pincode


@dataclass(slots=True)
class PincodeCheckResult:
    pincode: str
    valid_format: bool
    serviceable: bool
    reason: str | None = None
    city: str | None = None
    state: str | None = None
    cod_available: bool | None = None


def is_valid_pincode_format(pincode: str) -> bool:
    """Return True strictly for 6-digit Indian pincodes (no leading zero)."""
    return bool(_SIX_DIGIT_PINCODE_RE.match((pincode or "").strip()))


class PincodeValidator:
    """Validates 6-digit pincode format locally, then checks GET /v1/pincodes/{pincode}."""

    def __init__(self, tms_client: TMSClient) -> None:
        self._tms_client = tms_client

    async def validate(self, pincode: str) -> PincodeCheckResult:
        """Check pincode format first; only call TMS if strictly 6 digits."""
        cleaned = (pincode or "").strip()
        if not is_valid_pincode_format(cleaned):
            return PincodeCheckResult(
                pincode=cleaned,
                valid_format=False,
                serviceable=False,
                reason="invalid_format",
            )

        try:
            data = await self._tms_client.check_pincode(cleaned)
        except TMSClientError as exc:
            if exc.status_code in {400, 404, 422}:
                return PincodeCheckResult(
                    pincode=cleaned,
                    valid_format=True,
                    serviceable=False,
                    reason="unserviceable",
                )
            raise
        except TMSError:
            raise

        serviceable_flag = data.get("serviceable")
        if not isinstance(serviceable_flag, bool):
            # Fail closed if TMS returns an unexpected payload without explicit boolean
            return PincodeCheckResult(
                pincode=cleaned,
                valid_format=True,
                serviceable=False,
                reason="unknown_serviceability",
            )

        return PincodeCheckResult(
            pincode=cleaned,
            valid_format=True,
            serviceable=serviceable_flag,
            reason=None if serviceable_flag else (data.get("reason") or "unserviceable"),
            city=data.get("city"),
            state=data.get("state"),
            cod_available=data.get("cod_available"),
        )

    async def require_serviceable(self, pincode: str) -> PincodeCheckResult:
        """Validate and raise PincodeValidationError if invalid or unserviceable."""
        result = await self.validate(pincode)
        if not result.valid_format:
            raise PincodeValidationError(
                "Pincode must be exactly 6 digits.",
                reason="invalid_format",
                pincode=result.pincode,
            )
        if not result.serviceable:
            raise PincodeValidationError(
                f"Pincode is not serviceable ({result.reason}).",
                reason=result.reason or "unserviceable",
                pincode=result.pincode,
            )
        return result
