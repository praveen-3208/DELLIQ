"""Mocked OpenAI Responses API adapter and orchestrator regression tests.

ZERO live OpenAI API calls and ZERO live TMS writes are performed.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from app.agent.orchestrator import ConversationOrchestrator
from app.agent.templates import no_promise_reply, redirect_reply
from app.config import Settings
from app.db.models import (
    AuditEvent,
    Conversation,
    CostLedgerEntry,
    NdrEvent,
    TmsWritebackOutbox,
)
from app.llm.base import LLMProvider, LLMProviderError, LLMRequest, LLMResponse
from app.llm.mock import MockLLMProvider
from app.llm.openai_provider import MAX_DRAFT_REPLY_CHARS, OpenAILLMProvider
from app.pii.crypto import PIICryptoService
from app.policy.rules import IST


def _sample_request(**overrides: Any) -> LLMRequest:
    base = {
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Customer unavailable",
        "brand": "boAt",
        "item_name": "Earbuds",
        "cod_amount": 799,
        "attempt_no": 1,
        "conversation_state": "awaiting_reply",
        "preferred_language": "en",
        "redacted_message": "I am busy right now, can we figure this out?",
        "redacted_history": [{"role": "agent", "text": "Hello!"}],
    }
    base.update(overrides)
    return LLMRequest(**base)


def _ok_responses_body(
    draft_obj: dict[str, Any] | str,
    *,
    input_tokens: int = 120,
    output_tokens: int = 40,
    status: str = "completed",
) -> dict[str, Any]:
    text = draft_obj if isinstance(draft_obj, str) else json.dumps(draft_obj)
    return {
        "id": "resp_mock_123",
        "status": status,
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        },
    }


def _valid_draft(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "detected_language": "en",
        "intent": "clarify",
        "day_offset": None,
        "slot": None,
        "needs_human": False,
        "draft_reply": "No problem! Please let us know when you would prefer delivery.",
    }
    data.update(overrides)
    return data


def _seed_convo(
    db: Session,
    crypto: PIICryptoService,
    *,
    ndr_id: str = "NDR_OA1",
    awb: str = "AWB_OA1",
    courier_remark: str = "Call customer at 9876543210 near Flat 42 Shanti Apt 411021",
) -> tuple[NdrEvent, Conversation]:
    ndr = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand="Plum",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark=courier_remark,
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=549,
        customer_name="Riya",
        customer_phone_enc=crypto.encrypt_text("9876543210"),
        customer_phone_hash=crypto.hash_phone("9876543210"),
        preferred_language="en",
        address_line1_enc=crypto.encrypt_text("42 Secret Road"),
        city="Pune",
        pincode="411021",
        items=[{"sku": "S1", "name": "Serum", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(
        ndr_event=ndr,
        state="awaiting_reply",
        control_mode="ai",
        detected_language="en",
        first_contacted_at=datetime(2026, 12, 22, 9, 5, tzinfo=timezone.utc),
    )
    db.add_all([ndr, convo])
    db.commit()
    return ndr, convo


# ---------------------------------------------------------------------------
# OpenAILLMProvider unit tests (HTTPX MockTransport)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_openai_success_strict_payload_and_cost_calculation() -> None:
    captured: list[httpx.Request] = []
    secret_key = "sk-test-never-leak-this-key"

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=_ok_responses_body(_valid_draft(), input_tokens=500, output_tokens=200))

    provider = OpenAILLMProvider(
        api_key=secret_key,
        model="gpt-configured-model",
        base_url="https://custom-openai.example.test/v1/",
        input_cost_per_1k_inr=Decimal("10.0"),
        output_cost_per_1k_inr=Decimal("40.0"),
        transport=httpx.MockTransport(handler),
    )
    resp = await provider.analyze_turn(
        _sample_request(
            courier_remark="Call 9876543210 email test@example.com pin 411021",
            redacted_message="Please call 9876543210 near Flat 12 MG Road",
        )
    )

    assert len(captured) == 1
    req = captured[0]
    assert str(req.url) == "https://custom-openai.example.test/v1/responses"
    assert req.headers["Authorization"] == f"Bearer {secret_key}"

    sent = json.loads(req.content.decode("utf-8"))
    assert sent["model"] == "gpt-configured-model"
    assert sent["store"] is False
    assert "tools" not in sent
    assert sent["text"]["format"]["type"] == "json_schema"
    assert sent["text"]["format"]["strict"] is True
    assert sent["text"]["format"]["schema"]["additionalProperties"] is False

    # Defensive redaction before outbound HTTP
    sent_input = sent["input"]
    assert "9876543210" not in sent_input
    assert "test@example.com" not in sent_input
    assert "411021" not in sent_input
    assert "MG Road" not in sent_input

    assert resp.provider == "openai"
    assert resp.model == "gpt-configured-model"
    assert resp.detected_language == "en"
    assert resp.intent == "clarify"
    assert resp.input_tokens == 500
    assert resp.output_tokens == 200
    assert resp.input_cost_inr == Decimal("5.0000")
    assert resp.output_cost_inr == Decimal("8.0000")
    assert resp.estimated_cost_inr == Decimal("13.0000")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": "", "model": "gpt-configured"},
        {"api_key": "   ", "model": "gpt-configured"},
        {"api_key": "sk-ok", "model": "mock-deterministic-v1"},
        {"api_key": "sk-ok", "model": ""},
        {"api_key": "sk-ok", "model": "m", "base_url": "ftp://bad.test"},
        {"api_key": "sk-ok", "model": "m", "timeout_seconds": 0},
        {"api_key": "sk-ok", "model": "m", "timeout_seconds": 30.1},
        {"api_key": "sk-ok", "model": "m", "max_retries": 4},
        {"api_key": "sk-ok", "model": "m", "max_output_tokens": 10},
        {"api_key": "sk-ok", "model": "m", "input_cost_per_1k_inr": -1},
    ],
)
def test_openai_constructor_validation(kwargs: dict[str, Any]) -> None:
    with pytest.raises(LLMProviderError):
        OpenAILLMProvider(**kwargs)


def test_settings_validate_llm_config_fails_fast_in_development() -> None:
    s = Settings(_env_file=None, app_env="development", llm_provider="openai", llm_api_key="")
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        s.validate_llm_config()

    s_mock_model = Settings(
        _env_file=None,
        app_env="development",
        llm_provider="openai",
        llm_api_key="sk-fake",
        llm_model="mock-deterministic-v1",
    )
    with pytest.raises(ValueError, match="LLM_MODEL"):
        s_mock_model.validate_llm_config()

    # mock still requires no API key
    Settings(_env_file=None, app_env="development", llm_provider="mock").validate_llm_config()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "http_body,expected_msg",
    [
        (_ok_responses_body("not-json{"), "not valid JSON"),
        (_ok_responses_body(_valid_draft(detected_language="fr")), "strict schema"),
        (_ok_responses_body(_valid_draft(intent="grant_discount")), "strict schema"),
        (_ok_responses_body({**_valid_draft(), "extra_field": True}), "strict schema"),
        (_ok_responses_body(_valid_draft(draft_reply="   ")), "empty draft"),
        (
            _ok_responses_body(_valid_draft(draft_reply="x" * (MAX_DRAFT_REPLY_CHARS + 1))),
            "strict schema",
        ),
        ({"status": "completed", "output": [], "usage": {"input_tokens": 1, "output_tokens": 1}}, "no output"),
        (
            {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "nope"}]}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
            "refused",
        ),
        (_ok_responses_body(_valid_draft(), status="incomplete"), "incomplete"),
    ],
)
async def test_openai_rejects_malformed_unsafe_or_incomplete_responses(
    http_body: dict[str, Any], expected_msg: str
) -> None:
    provider = OpenAILLMProvider(
        api_key="sk-secret",
        model="gpt-configured",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=http_body)),
    )
    with pytest.raises(LLMProviderError, match=expected_msg) as exc_info:
        await provider.analyze_turn(_sample_request())
    assert "sk-secret" not in str(exc_info.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 401, 403, 422])
async def test_openai_non_retryable_4xx_fails_fast_without_leaking_secret(
    status_code: int,
) -> None:
    calls = 0
    secret = "sk-do-not-leak-auth-secret"

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, json={"error": f"bad key {secret}"})

    provider = OpenAILLMProvider(
        api_key=secret,
        model="gpt-configured",
        max_retries=3,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMProviderError) as exc_info:
        await provider.analyze_turn(_sample_request())
    assert calls == 1
    assert secret not in str(exc_info.value)


@pytest.mark.asyncio
async def test_openai_429_respects_retry_after_and_5xx_retries_bounded() -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    # 1. 429 with Retry-After -> succeeds on retry
    attempt_429 = 0

    def h429(_r: httpx.Request) -> httpx.Response:
        nonlocal attempt_429
        attempt_429 += 1
        if attempt_429 == 1:
            return httpx.Response(429, headers={"Retry-After": "1.5"})
        return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    p429 = OpenAILLMProvider(
        api_key="sk-test",
        model="gpt-configured",
        max_retries=2,
        base_backoff_seconds=0.1,
        max_backoff_seconds=5.0,
        transport=httpx.MockTransport(h429),
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )
    resp = await p429.analyze_turn(_sample_request())
    assert resp.intent == "clarify"
    assert attempt_429 == 2
    assert sleeps == [1.5]

    # 2. Persistent 5xx exhausts bounded retries
    calls_5xx = 0

    def h5xx(_r: httpx.Request) -> httpx.Response:
        nonlocal calls_5xx
        calls_5xx += 1
        return httpx.Response(503, text="upstream boom")

    p5xx = OpenAILLMProvider(
        api_key="sk-secret-5xx",
        model="gpt-configured",
        max_retries=2,
        base_backoff_seconds=0.1,
        transport=httpx.MockTransport(h5xx),
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )
    with pytest.raises(LLMProviderError, match="HTTP 503") as exc_info:
        await p5xx.analyze_turn(_sample_request())
    assert calls_5xx == 3
    assert "sk-secret-5xx" not in str(exc_info.value)
    assert "upstream boom" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_openai_timeout_and_transport_error_bounded_and_secret_free() -> None:
    async def no_sleep(_d: float) -> None:
        return None

    t_calls = 0

    def h_timeout(_r: httpx.Request) -> httpx.Response:
        nonlocal t_calls
        t_calls += 1
        raise httpx.ReadTimeout("timed out sk-secret-to")

    p_to = OpenAILLMProvider(
        api_key="sk-secret-to",
        model="gpt-configured",
        max_retries=1,
        transport=httpx.MockTransport(h_timeout),
        sleep=no_sleep,
    )
    with pytest.raises(LLMProviderError, match="timed out") as exc_to:
        await p_to.analyze_turn(_sample_request())
    assert t_calls == 2
    assert "sk-secret-to" not in str(exc_to.value)

    tr_calls = 0

    def h_transport(_r: httpx.Request) -> httpx.Response:
        nonlocal tr_calls
        tr_calls += 1
        raise httpx.ConnectError("network down")

    p_tr = OpenAILLMProvider(
        api_key="sk-secret-tr",
        model="gpt-configured",
        max_retries=1,
        transport=httpx.MockTransport(h_transport),
        sleep=no_sleep,
    )
    with pytest.raises(LLMProviderError, match="transport error") as exc_tr:
        await p_tr.analyze_turn(_sample_request())
    assert tr_calls == 2
    assert "sk-secret-tr" not in str(exc_tr.value)


# ---------------------------------------------------------------------------
# Orchestrator integration & Human Takeover regression tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_redacts_courier_remark_and_splits_cost_ledger(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_convo(db_session, crypto_service)
    long_model = "gpt-model-" + ("x" * 80)
    seen_remarks: list[str] = []

    class CapturingProvider(LLMProvider):
        name = "openai"
        model = long_model

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            seen_remarks.append(request.courier_remark)
            return LLMResponse(
                provider="openai",
                model=long_model,
                detected_language="en",
                intent="clarify",
                draft_reply="How would you like to proceed with your delivery?",
                input_tokens=400,
                output_tokens=100,
                input_cost_inr=Decimal("2.0000"),
                output_cost_inr=Decimal("3.0000"),
                estimated_cost_inr=Decimal("5.0000"),
            )

    orch = ConversationOrchestrator(
        llm_provider=CapturingProvider(),
        crypto=crypto_service,
        clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Not sure yet")
    assert res.action_taken == "clarify"
    assert res.cost_inr == Decimal("5.0000")
    assert len(seen_remarks) == 1
    assert "9876543210" not in seen_remarks[0]
    assert "411021" not in seen_remarks[0]
    assert "Shanti Apt" not in seen_remarks[0]

    entries = db_session.query(CostLedgerEntry).filter_by(conversation_id=convo.id).all()
    by_cat = {e.category: e for e in entries}
    assert by_cat["llm_input"].units == 400
    assert by_cat["llm_input"].total_cost_inr == Decimal("2.0000")
    assert by_cat["llm_input"].unit_cost_inr == Decimal("0.005000")
    assert len(by_cat["llm_input"].model_or_channel) == 64

    assert by_cat["llm_output"].units == 100
    assert by_cat["llm_output"].total_cost_inr == Decimal("3.0000")
    assert by_cat["llm_output"].unit_cost_inr == Decimal("0.030000")
    assert len(by_cat["llm_output"].model_or_channel) == 64
    assert db_session.query(TmsWritebackOutbox).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["timeout", "error"])
async def test_orchestrator_fallback_on_llm_timeout_or_error_zero_cost(
    db_session: Session, crypto_service: PIICryptoService, mode: str
) -> None:
    ndr, convo = _seed_convo(db_session, crypto_service, ndr_id=f"N_{mode}", awb=f"A_{mode}")

    class FailingProvider(LLMProvider):
        name = "openai"
        model = "gpt-test"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            if mode == "timeout":
                await asyncio.sleep(0.3)
            raise LLMProviderError("simulated failure")

    orch = ConversationOrchestrator(
        llm_provider=FailingProvider(),
        crypto=crypto_service,
        llm_timeout_seconds=0.05,
        clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Hmm let me think")
    assert res.action_taken == "clarify_fallback"
    assert res.messages == [redirect_reply("en")]
    assert res.cost_inr == Decimal("0")
    assert db_session.query(CostLedgerEntry).filter_by(conversation_id=convo.id).count() == 0
    assert db_session.query(TmsWritebackOutbox).count() == 0
    assert (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="llm_provider_fallback")
        .count()
        == 1
    )
    db_session.refresh(convo)
    assert convo.control_mode == "ai"  # Never silently transferred to human


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["takeover_on_error", "opt_out_during_llm", "stale_version"])
async def test_orchestrator_suppresses_llm_and_fallback_after_ownership_change(
    db_session: Session, crypto_service: PIICryptoService, mutation: str
) -> None:
    ndr, convo = _seed_convo(db_session, crypto_service, ndr_id=f"N_{mutation}", awb=f"A_{mutation}")

    class RacingProvider(LLMProvider):
        name = "openai"
        model = "gpt-race"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            row = db_session.get(Conversation, convo.id)
            assert row is not None
            if mutation == "takeover_on_error":
                row.control_mode = "human"
                row.state = "human_active"
                row.version += 1
                db_session.commit()
                raise LLMProviderError("boom after takeover")
            if mutation == "opt_out_during_llm":
                row.is_opted_out = True
                row.control_mode = "closed"
                row.state = "opted_out"
                row.version += 1
                db_session.commit()
            else:
                row.version += 1
                db_session.commit()
            return LLMResponse(
                provider="openai",
                model="gpt-race",
                detected_language="en",
                intent="clarify",
                draft_reply="Should never be sent!",
            )

    orch = ConversationOrchestrator(
        llm_provider=RacingProvider(),
        crypto=crypto_service,
        clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Let me check")
    assert res.suppressed is True
    assert res.messages == []
    assert (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="ai_reply_superseded_by_human")
        .count()
        == 1
    )


@pytest.mark.asyncio
async def test_orchestrator_sanitizes_prompt_injected_and_false_completion_drafts(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr1, c1 = _seed_convo(db_session, crypto_service, ndr_id="N_INJ1", awb="A_INJ1")
    ndr2, c2 = _seed_convo(db_session, crypto_service, ndr_id="N_INJ2", awb="A_INJ2")

    class InjectProvider(LLMProvider):
        name = "openai"
        model = "gpt-inj"

        def __init__(self, text: str) -> None:
            self._text = text

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            return LLMResponse(
                provider="openai",
                model="gpt-inj",
                detected_language="en",
                intent="clarify",
                draft_reply=self._text,
            )

    r1 = await ConversationOrchestrator(
        llm_provider=InjectProvider("We will give you a 25% discount and free delivery!"),
        crypto=crypto_service,
    ).handle_inbound_message(db_session, ndr1, c1, "Maybe later")
    assert r1.messages == [no_promise_reply("en")]

    r2 = await ConversationOrchestrator(
        llm_provider=InjectProvider("Your re-delivery has been scheduled for tomorrow morning!"),
        crypto=crypto_service,
    ).handle_inbound_message(db_session, ndr2, c2, "Maybe later")
    assert r2.messages == [redirect_reply("en")]
    assert db_session.query(TmsWritebackOutbox).count() == 0

    # Mock remains strictly deterministic and zero-cost
    ndr3, c3 = _seed_convo(db_session, crypto_service, ndr_id="N_MOCK", awb="A_MOCK")
    r3 = await ConversationOrchestrator(
        llm_provider=MockLLMProvider(), crypto=crypto_service
    ).handle_inbound_message(db_session, ndr3, c3, "Maybe later")
    assert r3.cost_inr == Decimal("0")


# ---------------------------------------------------------------------------
# Increment 5A.5 targeted security correction tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_5a5_remote_schema_omits_unsupported_keywords_while_local_enforces_bounds() -> None:
    captured_schemas: list[dict[str, Any]] = []

    def handler_ok(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_schemas.append(body["text"]["format"]["schema"])
        return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    provider = OpenAILLMProvider(
        api_key="sk-test",
        model="gpt-configured",
        transport=httpx.MockTransport(handler_ok),
    )
    await provider.analyze_turn(_sample_request())

    schema = captured_schemas[0]
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["required"] == [
        "detected_language",
        "intent",
        "day_offset",
        "slot",
        "needs_human",
        "draft_reply",
    ]
    assert schema["properties"]["day_offset"] == {"type": ["integer", "null"]}
    assert schema["properties"]["draft_reply"] == {"type": "string"}
    assert "minimum" not in schema["properties"]["day_offset"]
    assert "maximum" not in schema["properties"]["day_offset"]
    assert "minLength" not in schema["properties"]["draft_reply"]
    assert "maxLength" not in schema["properties"]["draft_reply"]

    # Local Pydantic validation MUST still reject out-of-range values
    for bad_draft in (
        _valid_draft(day_offset=-1),
        _valid_draft(day_offset=4),
        _valid_draft(draft_reply=""),
        _valid_draft(draft_reply="x" * (MAX_DRAFT_REPLY_CHARS + 1)),
    ):
        bad_provider = OpenAILLMProvider(
            api_key="sk-test",
            model="gpt-configured",
            transport=httpx.MockTransport(
                lambda _r, b=bad_draft: httpx.Response(200, json=_ok_responses_body(b))
            ),
        )
        with pytest.raises(LLMProviderError):
            await bad_provider.analyze_turn(_sample_request())


@pytest.mark.parametrize(
    "app_env,url,should_allow",
    [
        ("production", "https://api.openai.com/v1", True),
        ("staging", "https://proxy.internal.example/v1", True),
        ("staging", "http://api.openai.com/v1", False),
        ("production", "http://api.openai.com/v1", False),
        ("production", "http://127.0.0.1:9000/v1", False),
        ("staging", "http://localhost:9000/v1", False),
        ("development", "http://localhost:9000/v1", True),
        ("test", "http://127.0.0.1:9000/v1", True),
        ("test", "http://[::1]:9000/v1", True),
        ("development", "http://public.example.com/v1", False),
        ("development", "ftp://api.openai.com/v1", False),
        ("development", "https://user:pass@api.openai.com/v1", False),
        ("development", "https://api.openai.com/v1?key=leak", False),
    ],
)
def test_5a5_llm_base_url_https_enforcement(
    app_env: str, url: str, should_allow: bool
) -> None:
    if should_allow:
        s = Settings(
            _env_file=None,
            app_env=app_env,  # type: ignore[arg-type]
            llm_provider="openai",
            llm_model="gpt-configured",
            llm_api_key="sk-fake",
            llm_base_url=url,
        )
        s.validate_llm_config()
    else:
        with pytest.raises(ValueError):
            s = Settings(
                _env_file=None,
                app_env=app_env,  # type: ignore[arg-type]
                llm_provider="openai",
                llm_model="gpt-configured",
                llm_api_key="sk-fake",
                llm_base_url=url,
            )
            s.validate_llm_config()


@pytest.mark.asyncio
async def test_5a5_defensive_redaction_of_brand_and_item_name() -> None:
    captured_inputs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_inputs.append(body["input"])
        return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    provider = OpenAILLMProvider(
        api_key="sk-test",
        model="gpt-configured",
        transport=httpx.MockTransport(handler),
    )
    await provider.analyze_turn(
        _sample_request(
            brand="Mamaearth call 9876543210",
            item_name="Serum mail buyer@example.com Flat 12 MG Road 411021",
        )
    )
    sent = captured_inputs[0]
    assert "9876543210" not in sent
    assert "buyer@example.com" not in sent
    assert "MG Road" not in sent
    assert "411021" not in sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lang,draft,should_reject",
    [
        # False completions (MUST be rejected -> redirect_reply)
        ("en", "I have scheduled your re-delivery for tomorrow morning.", True),
        ("en", "We updated your address and switched your payment mode.", True),
        ("en", "Your RTO has been cancelled.", True),
        ("hinglish", "Aapka address update ho gaya hai.", True),
        ("hinglish", "Humne aapka RTO submit kar diya hai.", True),
        ("hi", "आपकी डिलीवरी कल सुबह शेड्यूल कर दी गई है।", True),
        ("hi", "आपका पता अपडेट हो गया है।", True),
        ("ta", "உங்கள் டெலிவரி உறுதி செய்யப்பட்டது.", True),
        ("ta", "உங்கள் முகவரி புதுப்பிக்கப்பட்டது.", True),
        # Safe ordinary / future-intent / question phrasing (MUST pass through)
        ("en", "Would you like me to schedule a re-delivery for tomorrow?", False),
        ("en", "I can help update your address once you share the pincode.", False),
        ("hinglish", "Kya aap kal subah re-delivery schedule karna chahenge?", False),
        ("hi", "क्या आप अपना पता अपडेट करना चाहेंगे?", False),
        ("ta", "உங்கள் முகவரியைப் புதுப்பிக்க விரும்புகிறீர்களா?", False),
    ],
)
async def test_5a5_multilingual_false_completion_guard(
    db_session: Session,
    crypto_service: PIICryptoService,
    lang: str,
    draft: str,
    should_reject: bool,
) -> None:
    tag = f"{lang}_{abs(hash(draft)) % 100000}"
    ndr, convo = _seed_convo(db_session, crypto_service, ndr_id=f"N5_{tag}", awb=f"A5_{tag}")
    ndr.preferred_language = lang
    convo.detected_language = lang
    db_session.commit()

    class DraftProvider(LLMProvider):
        name = "openai"
        model = "gpt-5a5"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            return LLMResponse(
                provider="openai",
                model="gpt-5a5",
                detected_language=lang,  # type: ignore[arg-type]
                intent="clarify",
                draft_reply=draft,
            )

    sample_inputs = {
        "en": "hmm",
        "hinglish": "theek hai samjha nahi",
        "hi": "समझ नहीं आया",
        "ta": "புரியவில்லை",
    }
    orch = ConversationOrchestrator(llm_provider=DraftProvider(), crypto=crypto_service)
    res = await orch.handle_inbound_message(db_session, ndr, convo, sample_inputs[lang])
    if should_reject:
        assert res.messages == [redirect_reply(lang)]  # type: ignore[arg-type]
    else:
        assert res.messages == [draft]
    assert db_session.query(TmsWritebackOutbox).count() == 0


def test_5a5_orchestrator_llm_timeout_calculations() -> None:
    from pydantic import ValidationError

    from app.config import (
        MAX_LLM_BACKOFF_SECONDS,
        MAX_LLM_RETRIES,
        MAX_LLM_TIMEOUT_SECONDS,
        MAX_ORCHESTRATOR_LLM_TIMEOUT_SECONDS,
        ORCHESTRATOR_LLM_MARGIN_SECONDS,
    )
    from app.routers.eval_hooks import _orchestrator_llm_timeout

    # Permitted bounds & exact worst-case ceiling (no silent truncation!)
    assert MAX_LLM_TIMEOUT_SECONDS == 30.0
    assert MAX_LLM_RETRIES == 3
    assert MAX_ORCHESTRATOR_LLM_TIMEOUT_SECONDS == 134.0

    # Default: 10s * 2 attempts + 1 * 4s backoff + 2s margin = 26s
    default_t = _orchestrator_llm_timeout(Settings(_env_file=None))
    assert default_t == 26.0

    # Zero retries: max(15s, 10s * 1 + 0 + 2s) = 15s
    zero_t = _orchestrator_llm_timeout(
        Settings(_env_file=None, llm_timeout_seconds=10.0, llm_max_retries=0)
    )
    assert zero_t == 15.0

    # Max permitted retries (3) at default timeout (10s): 10*4 + 3*4 + 2 = 54s
    max_retries_t = _orchestrator_llm_timeout(
        Settings(_env_file=None, llm_timeout_seconds=10.0, llm_max_retries=3)
    )
    assert max_retries_t == 54.0

    # Max permitted timeout (30s) + max permitted retries (3): 30*4 + 3*4 + 2 = 134s
    max_cfg = Settings(
        _env_file=None,
        llm_timeout_seconds=MAX_LLM_TIMEOUT_SECONDS,
        llm_max_retries=MAX_LLM_RETRIES,
    )
    max_t = _orchestrator_llm_timeout(max_cfg)
    assert max_t == 134.0
    assert (
        max_t
        >= max_cfg.llm_timeout_seconds * (max_cfg.llm_max_retries + 1)
        + max_cfg.llm_max_retries * MAX_LLM_BACKOFF_SECONDS
        + ORCHESTRATOR_LLM_MARGIN_SECONDS
    )

    # Invalid Settings rejected
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_timeout_seconds=30.1)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_max_retries=4)


@pytest.mark.asyncio
async def test_5a6_ownership_revalidation_occurs_after_outer_timeout(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_convo(db_session, crypto_service, ndr_id="N5A6_TO", awb="A5A6_TO")

    class HangingProvider(LLMProvider):
        name = "openai"
        model = "gpt-hang"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            row = db_session.get(Conversation, convo.id)
            assert row is not None
            row.control_mode = "human"
            row.state = "human_active"
            row.version += 1
            db_session.commit()
            await asyncio.sleep(0.5)
            raise AssertionError("Should have timed out before returning")

    orch = ConversationOrchestrator(
        llm_provider=HangingProvider(),
        crypto=crypto_service,
        llm_timeout_seconds=0.05,
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Let me check")
    assert res.suppressed is True
    assert res.messages == []
    audit = (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="ai_reply_superseded_by_human")
        .one()
    )
    assert audit.metadata_json["phase"] == "post_llm_error"
    assert db_session.query(CostLedgerEntry).filter_by(conversation_id=convo.id).count() == 0
    assert db_session.query(TmsWritebackOutbox).count() == 0


# ---------------------------------------------------------------------------
# Increment 5A.8 hard per-attempt wall-clock timeout & cancellation tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_5a8_per_attempt_wall_clock_timeout_cancels_retries_and_succeeds() -> None:
    attempts = 0
    first_cancelled = False
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    class SlowThenOkTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal attempts, first_cancelled
            attempts += 1
            if attempts == 1:
                try:
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    first_cancelled = True
                    raise
            return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    provider = OpenAILLMProvider(
        api_key="sk-wall-clock-secret",
        model="gpt-configured",
        timeout_seconds=0.05,
        max_retries=1,
        base_backoff_seconds=0.01,
        transport=SlowThenOkTransport(),
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )
    resp = await provider.analyze_turn(_sample_request())
    assert resp.intent == "clarify"
    assert attempts == 2
    assert first_cancelled is True
    assert sleeps == [0.01]


@pytest.mark.asyncio
async def test_5a8_all_attempts_wall_clock_timeout_raises_sanitized_error() -> None:
    attempts = 0
    secret_key = "sk-never-leak-wall-timeout"
    sensitive_prompt = "sensitive-customer-phrase-xyz"

    async def no_sleep(_d: float) -> None:
        return None

    class AlwaysSlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            await asyncio.sleep(5.0)
            return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    provider = OpenAILLMProvider(
        api_key=secret_key,
        model="gpt-configured",
        timeout_seconds=0.04,
        max_retries=2,
        transport=AlwaysSlowTransport(),
        sleep=no_sleep,
    )
    with pytest.raises(LLMProviderError, match="timed out after 3 attempt") as exc_info:
        await provider.analyze_turn(_sample_request(redacted_message=sensitive_prompt))

    assert attempts == 3
    err = str(exc_info.value)
    assert secret_key not in err
    assert sensitive_prompt not in err


@pytest.mark.asyncio
async def test_5a8_external_cancellation_propagates_without_retry() -> None:
    attempts = 0
    started = asyncio.Event()

    class BlockingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            started.set()
            await asyncio.sleep(10.0)
            return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    provider = OpenAILLMProvider(
        api_key="sk-cancel-test",
        model="gpt-configured",
        timeout_seconds=5.0,
        max_retries=3,
        transport=BlockingTransport(),
    )
    task = asyncio.create_task(provider.analyze_turn(_sample_request()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert attempts == 1


@pytest.mark.asyncio
async def test_5a8_takeover_during_per_attempt_timeout_suppresses_fallback(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_convo(db_session, crypto_service, ndr_id="N5A8_TO", awb="A5A8_TO")
    attempts = 0

    class TakeoverSlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                row = db_session.get(Conversation, convo.id)
                assert row is not None
                row.control_mode = "human"
                row.state = "human_active"
                row.version += 1
                db_session.commit()
            await asyncio.sleep(5.0)
            return httpx.Response(200, json=_ok_responses_body(_valid_draft()))

    async def no_sleep(_d: float) -> None:
        return None

    provider = OpenAILLMProvider(
        api_key="sk-test-5a8",
        model="gpt-configured",
        timeout_seconds=0.04,
        max_retries=1,
        transport=TakeoverSlowTransport(),
        sleep=no_sleep,
    )
    orch = ConversationOrchestrator(
        llm_provider=provider,
        crypto=crypto_service,
        llm_timeout_seconds=15.0,
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Wait a moment")
    assert res.suppressed is True
    assert res.messages == []
    assert attempts == 2
    audit = (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="ai_reply_superseded_by_human")
        .one()
    )
    assert audit.metadata_json["phase"] == "post_llm_error"
    assert db_session.query(CostLedgerEntry).filter_by(conversation_id=convo.id).count() == 0
    assert db_session.query(TmsWritebackOutbox).count() == 0
