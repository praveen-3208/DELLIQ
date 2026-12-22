"""Tests for strict 6-digit pincode format check and GET /v1/pincodes/{pincode}."""

from __future__ import annotations

import httpx
import pytest

from app.tms.client import TMSClient
from app.tms.pincode import (
    PincodeValidationError,
    PincodeValidator,
    is_valid_pincode_format,
)


@pytest.mark.parametrize(
    "bad_pin",
    ["", "41102", "11001", "64101", "40002", "80001", "22601", "012345", "5600389", "56A038"],
)
@pytest.mark.asyncio
async def test_invalid_pincode_rejected_locally_without_tms_call(bad_pin: str) -> None:
    assert is_valid_pincode_format(bad_pin) is False
    tms_called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal tms_called
        tms_called = True
        return httpx.Response(200, json={"serviceable": True})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(handler),
    ) as client:
        validator = PincodeValidator(client)
        res = await validator.validate(bad_pin)
        assert res.valid_format is False
        assert res.serviceable is False
        assert res.reason == "invalid_format"

        with pytest.raises(PincodeValidationError, match="6 digits"):
            await validator.require_serviceable(bad_pin)

    assert tms_called is False


@pytest.mark.asyncio
async def test_serviceable_unserviceable_and_404_pincodes() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        pin = request.url.path.rsplit("/", 1)[-1]
        if pin == "560038":
            return httpx.Response(200, json={"serviceable": True, "city": "Bengaluru"})
        if pin == "999999":
            return httpx.Response(200, json={"serviceable": False, "reason": "no_hub"})
        if pin == "888888":
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={"city": "Unknown"})  # missing boolean -> fail closed

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(handler),
    ) as client:
        validator = PincodeValidator(client)
        ok = await validator.require_serviceable("560038")
        assert ok.serviceable is True
        assert ok.city == "Bengaluru"

        unserv = await validator.validate("999999")
        assert unserv.valid_format is True
        assert unserv.serviceable is False
        assert unserv.reason == "no_hub"

        not_found = await validator.validate("888888")
        assert not_found.serviceable is False

        unknown = await validator.validate("777777")
        assert unknown.serviceable is False
        assert unknown.reason == "unknown_serviceability"

    assert requested_paths == [
        "/v1/pincodes/560038",
        "/v1/pincodes/999999",
        "/v1/pincodes/888888",
        "/v1/pincodes/777777",
    ]
