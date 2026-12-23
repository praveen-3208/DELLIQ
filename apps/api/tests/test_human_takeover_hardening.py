"""Comprehensive Increment 4.1 Human Takeover Hardening tests (SQLite / mocked TMS).

Covers:
1. Operator auth/RBAC (503 fail-closed, 401 invalid/missing/revoked, 403 ops_agent,
   200 ops_lead/admin, 422 caller-supplied agent_id spoofing rejected).
2. Exact resolution <-> reason_code consistency matrix (422 on mismatches).
3. Startup OPS_OPERATOR_CREDENTIALS_JSON validation & transport security (HTTPS outside loopback).
4. Log redaction for Authorization headers, plaintext tokens, and SHA-256 digests.
5. operator_note privacy: max 160, phone/email/pincode/address rejected 422,
   plain name/indirect detail NEVER persisted in immutable audit_events metadata.
6. Dispatch identity vs lease ownership: late 2xx matching dispatch_attempt_id promotes
   uncertain_dispatch -> succeeded after lease cleared; mismatched or resolved never overwritten.
7. Overall HTTP deadline timeout -> uncertain_dispatch (0 auto re-POSTs); pre-dispatch
   'processing' crash -> failed_retryable; post-dispatch 'dispatching' crash -> uncertain_dispatch.
8. Causal reconciliation strictly against verified {at, event, detail} timeline schema.
9. Takeover blocking (409 on processing/dispatching/uncertain_dispatch) + legal opt-out preserved.
10. Closed/resolved 409 guards, safe pre_takeover_state restore, paused_human resume/superseded/expired,
    uniform version increments & stale expected_version 409, auto-escalation separation.
11. Eval hook outbox scoping (conversation A never drains conversation B).
12. Async LLM & pincode await ownership revalidation (no AI reply or write after takeover).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agent.eval_sessions import get_eval_key_store
from app.agent.orchestrator import ConversationOrchestrator
from app.agent.reminders import ReminderSweeper
from app.auth.operator_auth import parse_operator_credentials
from app.config import Settings
from app.db.models import (
    AuditEvent,
    Conversation,
    Message,
    NdrEvent,
    OptOutRegistry,
    TmsWritebackOutbox,
)
from app.db.session import get_db
from app.llm.base import LLMProvider, LLMRequest, LLMResponse
from app.llm.mock import MockLLMProvider
from app.main import create_app
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.pii.redactor import redact_log_data
from app.policy.rules import IST, next_valid_reattempt_dates
from app.tms.client import TMSClient
from app.tms.outbox import (
    OutboxWorker,
    enqueue_writeback,
    has_causal_reconciliation_evidence,
    resume_paused_outbox_rows,
)
from app.tms.pincode import PincodeValidator
from app.tms.rate_limiter import PriorityRateLimiter


def _sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _make_creds_json(entries: list[tuple[str, str, str]]) -> str:
    return json.dumps(
        [
            {"operator_id": op_id, "role": role, "token_sha256": _sha256_hex(tok)}
            for op_id, role, tok in entries
        ]
    )


def _seed(
    db: Session,
    crypto: PIICryptoService,
    *,
    ndr_id: str = "NDR_H1",
    awb: str = "AWB_H1",
    reason_code: str = "CUSTOMER_NOT_REACHABLE",
    state: str = "awaiting_reply",
    control_mode: str = "ai",
    phone: str = "9876543210",
) -> tuple[NdrEvent, Conversation]:
    ndr = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand="Mamaearth",
        reason_code=reason_code,
        courier_remark="Not reachable",
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=599,
        customer_name="Kiran",
        customer_phone_enc=crypto.encrypt_text(phone),
        customer_phone_hash=crypto.hash_phone(phone),
        preferred_language="en",
        address_line1_enc=crypto.encrypt_text("12 Secret Lane"),
        city="Pune",
        pincode="411021",
        items=[{"sku": "S1", "name": "Serum", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(
        ndr_event=ndr,
        state=state,
        control_mode=control_mode,
        detected_language="en",
        first_contacted_at=datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc),
    )
    db.add_all([ndr, convo])
    db.commit()
    return ndr, convo


def _seed_uncertain(
    db: Session,
    crypto: PIICryptoService,
    *,
    ndr_id: str = "NDR_UNC",
    awb: str = "AWB_UNC",
    action_type: str = "reattempt",
    payload: dict[str, Any] | None = None,
) -> tuple[NdrEvent, Conversation, TmsWritebackOutbox]:
    ndr, convo = _seed(db, crypto, ndr_id=ndr_id, awb=awb, state="writeback_queued")
    entry, _ = enqueue_writeback(
        db,
        crypto,
        ndr_event=ndr,
        conversation=convo,
        action_type=action_type,  # type: ignore[arg-type]
        payload=payload or {"date": "2026-12-23", "slot": "morning", "note": ""},
    )
    entry.status = "uncertain_dispatch"
    entry.dispatch_attempt_id = uuid.uuid4()
    entry.dispatch_started_at = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    entry.lease_owner = None
    entry.lease_token = None
    entry.lease_expires_at = None
    db.commit()
    return ndr, convo, entry


def _make_client(db: Session, monkeypatch: pytest.MonkeyPatch, settings: Settings) -> TestClient:
    monkeypatch.setattr("app.auth.operator_auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.ops.get_settings", lambda: settings)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db)
    return TestClient(app, base_url="http://127.0.0.1:8000")


# ---------------------------------------------------------------------------
# 1. Operator credential validation & transport security
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_json",
    [
        "{not-json",
        '{"operator_id":"a","role":"admin","token_sha256":"' + "a" * 64 + '"}',
        json.dumps([{"operator_id": "a", "role": "admin"}]),
        json.dumps([{"operator_id": "a", "role": "admin", "token_sha256": "a" * 64, "extra": 1}]),
        json.dumps([{"operator_id": "   ", "role": "admin", "token_sha256": "a" * 64}]),
        json.dumps([{"operator_id": "a", "role": "superadmin", "token_sha256": "a" * 64}]),
        json.dumps([{"operator_id": "a", "role": "admin", "token_sha256": "A" * 64}]),
        json.dumps([{"operator_id": "a", "role": "admin", "token_sha256": "abc123"}]),
        json.dumps(
            [
                {"operator_id": "dup", "role": "admin", "token_sha256": "a" * 64},
                {"operator_id": "dup", "role": "ops_lead", "token_sha256": "b" * 64},
            ]
        ),
        json.dumps(
            [
                {"operator_id": "a", "role": "admin", "token_sha256": "a" * 64},
                {"operator_id": "b", "role": "ops_lead", "token_sha256": "a" * 64},
            ]
        ),
    ],
)
def test_startup_operator_credentials_rejects_malformed_configs(bad_json: str) -> None:
    with pytest.raises(ValueError):
        parse_operator_credentials(bad_json)


def test_log_redactor_strips_tokens_and_digests() -> None:
    raw_token = "op_super_secret_token_xyz"
    digest = _sha256_hex(raw_token)
    redacted = redact_log_data(
        {
            "authorization": f"Bearer {raw_token}",
            "operator_token": raw_token,
            "token_sha256": digest,
            "ops_operator_credentials_json": "[]",
            "message": f"auth header Bearer {raw_token}",
        }
    )
    serialized = json.dumps(redacted)
    assert raw_token not in serialized
    assert digest not in serialized
    assert redacted["authorization"] == "<REDACTED>"
    assert redacted["operator_token"] == "<REDACTED>"
    assert redacted["token_sha256"] == "<REDACTED>"
    assert redacted["ops_operator_credentials_json"] == "<REDACTED>"


def test_resolve_uncertain_auth_rbac_transport_and_revocation(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ndr, convo, entry = _seed_uncertain(db_session, crypto_service)
    url = f"/api/ops/conversations/{convo.id}/outbox/{entry.id}/resolve-uncertain"
    valid_body = {
        "resolution": "mark_applied",
        "reason_code": "tms_timeline_confirmed",
        "operator_verified_in_tms": True,
        "confirm_risk_acknowledged": True,
    }

    # Empty credentials -> 503 fail-closed
    c_empty = _make_client(
        db_session,
        monkeypatch,
        Settings(_env_file=None, app_env="test", ops_operator_credentials_json=""),
    )
    assert c_empty.post(url, json=valid_body).status_code == 503

    tok_agent = "agent-secret-token"
    tok_lead = "lead-secret-token"
    creds = _make_creds_json(
        [
            ("op-agent-1", "ops_agent", tok_agent),
            ("op-lead-1", "ops_lead", tok_lead),
        ]
    )
    settings_dev = Settings(_env_file=None, app_env="test", ops_operator_credentials_json=creds)
    client = _make_client(db_session, monkeypatch, settings_dev)

    # Missing / wrong token -> 401
    assert client.post(url, json=valid_body).status_code == 401
    assert (
        client.post(url, json=valid_body, headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )

    # ops_agent role -> 403
    assert (
        client.post(
            url, json=valid_body, headers={"Authorization": f"Bearer {tok_agent}"}
        ).status_code
        == 403
    )

    # Caller-supplied agent_id spoofing -> 422 (extra="forbid")
    assert (
        client.post(
            url,
            json={**valid_body, "agent_id": "spoofed-admin"},
            headers={"Authorization": f"Bearer {tok_lead}"},
        ).status_code
        == 422
    )

    # Non-loopback HTTP (production env) -> 403
    settings_prod = Settings(
        _env_file=None, app_env="production", ops_operator_credentials_json=creds
    )
    c_prod = _make_client(db_session, monkeypatch, settings_prod)
    assert (
        c_prod.post(
            url, json=valid_body, headers={"Authorization": f"Bearer {tok_lead}"}
        ).status_code
        == 403
    )

    # Revoked token -> 401
    c_revoked = _make_client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            ops_operator_credentials_json=_make_creds_json([("op-lead-2", "ops_lead", "new-tok")]),
        ),
    )
    assert (
        c_revoked.post(
            url, json=valid_body, headers={"Authorization": f"Bearer {tok_lead}"}
        ).status_code
        == 401
    )

    # HTTPS / CIDR-pinned trusted proxy works in production + ops_lead succeeds
    settings_prod_proxy = Settings(
        _env_file=None,
        app_env="production",
        trust_proxy_headers=True,
        trusted_proxy_cidrs="172.30.0.10/32",
        ops_operator_credentials_json=creds,
    )
    app_https = create_app()
    monkeypatch.setattr("app.auth.operator_auth.get_settings", lambda: settings_prod_proxy)
    monkeypatch.setattr("app.routers.ops.get_settings", lambda: settings_prod_proxy)
    monkeypatch.setattr("app.main.get_settings", lambda: settings_prod_proxy)
    app_https.dependency_overrides[get_db] = lambda: (yield db_session)
    c_https = TestClient(
        app_https,
        base_url="http://127.0.0.1:8000",
        client=("172.30.0.10", 54321),
    )
    r_ok = c_https.post(
        url,
        json={**valid_body, "operator_note": "Spoke with Ananya in ops chat"},
        headers={
            "Authorization": f"Bearer {tok_lead}",
            "X-Forwarded-Proto": "https",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["resolved_by"] == "op-lead-1"
    assert r_ok.json()["operator_role"] == "ops_lead"
    assert r_ok.json()["status"] == "succeeded"
    assert tok_lead not in r_ok.text

    # Immutable audit_events stores structured fields + has_operator_note ONLY (zero raw note text)
    audit = (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="writeback_uncertain_operator_resolved")
        .one()
    )
    assert audit.actor_id == "op-lead-1"
    assert audit.metadata_json["operator_role"] == "ops_lead"
    assert audit.metadata_json["has_operator_note"] is True
    meta_str = json.dumps(audit.metadata_json)
    assert "Ananya" not in meta_str
    assert "ops chat" not in meta_str
    assert tok_lead not in meta_str
    assert _sha256_hex(tok_lead) not in meta_str


@pytest.mark.parametrize(
    "resolution,reason_code,expected_status",
    [
        ("mark_applied", "tms_timeline_confirmed", 200),
        ("mark_applied", "courier_app_confirmed", 200),
        ("mark_applied", "brand_ops_confirmed", 200),
        ("mark_applied", "other_verified", 200),
        ("mark_applied", "tms_not_found_after_wait", 422),
        ("mark_not_applied_cancel", "tms_not_found_after_wait", 200),
        ("mark_not_applied_cancel", "brand_ops_confirmed", 200),
        ("mark_not_applied_cancel", "other_verified", 200),
        ("mark_not_applied_cancel", "tms_timeline_confirmed", 422),
        ("mark_not_applied_cancel", "courier_app_confirmed", 422),
    ],
)
def test_resolve_uncertain_reason_code_matrix(
    db_session: Session,
    crypto_service: PIICryptoService,
    monkeypatch: pytest.MonkeyPatch,
    resolution: str,
    reason_code: str,
    expected_status: int,
) -> None:
    _ndr, convo, entry = _seed_uncertain(db_session, crypto_service)
    tok = "admin-tok"
    client = _make_client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            ops_operator_credentials_json=_make_creds_json([("admin-1", "admin", tok)]),
        ),
    )
    resp = client.post(
        f"/api/ops/conversations/{convo.id}/outbox/{entry.id}/resolve-uncertain",
        json={
            "resolution": resolution,
            "reason_code": reason_code,
            "operator_verified_in_tms": True,
            "confirm_risk_acknowledged": True,
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert resp.status_code == expected_status


@pytest.mark.parametrize(
    "bad_note",
    [
        "x" * 161,
        "Call customer at 9876543210",
        "Email is user@example.com",
        "Checked pincode 411021",
        "Near Flat 302 Shanti Apt",
    ],
)
def test_resolve_uncertain_operator_note_length_and_pii_safeguards(
    db_session: Session,
    crypto_service: PIICryptoService,
    monkeypatch: pytest.MonkeyPatch,
    bad_note: str,
) -> None:
    _ndr, convo, entry = _seed_uncertain(db_session, crypto_service)
    tok = "lead-tok"
    client = _make_client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            ops_operator_credentials_json=_make_creds_json([("lead-1", "ops_lead", tok)]),
        ),
    )
    resp = client.post(
        f"/api/ops/conversations/{convo.id}/outbox/{entry.id}/resolve-uncertain",
        json={
            "resolution": "mark_applied",
            "reason_code": "brand_ops_confirmed",
            "operator_note": bad_note,
            "operator_verified_in_tms": True,
            "confirm_risk_acknowledged": True,
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 2. Causal reconciliation against verified {at, event, detail} timeline
# ---------------------------------------------------------------------------


def test_causal_reconciliation_verified_timeline_rules() -> None:
    started = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    payload = {"date": "2026-12-23", "slot": "evening", "note": ""}

    # 1. Exact matching post-dispatch event -> True
    ok, reason = has_causal_reconciliation_evidence(
        action_type="reattempt",
        payload=payload,
        dispatch_started_at=started,
        shipment_response={
            "timeline": [
                {
                    "at": "2026-12-22T12:00:05Z",
                    "event": "REATTEMPT_SCHEDULED",
                    "detail": "Scheduled for 2026-12-23 evening slot",
                }
            ]
        },
    )
    assert ok is True
    assert reason == "matched_reattempt_scheduled"

    # 2. Pre-dispatch matching event -> False
    ok, _ = has_causal_reconciliation_evidence(
        action_type="reattempt",
        payload=payload,
        dispatch_started_at=started,
        shipment_response={
            "timeline": [
                {
                    "at": "2026-12-22T11:59:59Z",
                    "event": "REATTEMPT_SCHEDULED",
                    "detail": "Scheduled for 2026-12-23 evening slot",
                }
            ]
        },
    )
    assert ok is False

    # 3. Wrong date or slot -> False
    ok, _ = has_causal_reconciliation_evidence(
        action_type="reattempt",
        payload=payload,
        dispatch_started_at=started,
        shipment_response={
            "timeline": [
                {
                    "at": "2026-12-22T12:01:00Z",
                    "event": "REATTEMPT_SCHEDULED",
                    "detail": "Scheduled for 2026-12-23 morning slot",
                }
            ]
        },
    )
    assert ok is False

    # 4. Missing / naive / malformed `at` or wrong key `timestamp` -> False
    for entry in [
        {"event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 evening"},
        {"timestamp": "2026-12-22T12:01:00Z", "event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 evening"},
        {"at": "2026-12-22T12:01:00", "event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 evening"},
        {"at": "not-an-iso-date", "event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 evening"},
    ]:
        ok, _ = has_causal_reconciliation_evidence(
            action_type="reattempt",
            payload=payload,
            dispatch_started_at=started,
            shipment_response={"timeline": [entry]},
        )
        assert ok is False

    # 5. Missing or ambiguous detail (two dates or two slots) -> False
    for detail in ["", "Scheduled for 2026-12-23", "Changed 2026-12-23 morning to 2026-12-23 evening"]:
        ok, _ = has_causal_reconciliation_evidence(
            action_type="reattempt",
            payload=payload,
            dispatch_started_at=started,
            shipment_response={
                "timeline": [
                    {
                        "at": "2026-12-22T12:02:00Z",
                        "event": "REATTEMPT_SCHEDULED",
                        "detail": detail,
                    }
                ]
            },
        )
        assert ok is False

    # 6. Unverified action types (address, payment-mode, rto) -> fail closed
    for act in ("address", "payment-mode", "rto"):
        ok, rsn = has_causal_reconciliation_evidence(
            action_type=act,
            payload={"mode": "prepaid"},
            dispatch_started_at=started,
            shipment_response={"status": "updated", "payment_mode": "prepaid", "timeline": []},
        )
        assert ok is False
        assert rsn == "unsupported_action_evidence"


# ---------------------------------------------------------------------------
# 3. Dispatch identity vs lease ownership, recovery & overall HTTP deadline
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatch_identity_vs_lease_recovery_and_late_completion(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, state="writeback_queued")
    entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "morning", "note": ""},
    )

    # Simulate crashed pre-dispatch 'processing' row -> recovers to failed_retryable
    entry.status = "processing"
    entry.attempts = 1
    entry.dispatch_started_at = None
    entry.lease_token = "tok-pre"
    entry.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()

    async with TMSClient(
        base_url="https://tms.test",
        api_key="k",
        max_retries=0,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    ) as client:
        worker = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=0.1, lease_ttl_seconds=5)
        assert worker.recover_expired_leases(db_session) == 1
        db_session.refresh(entry)
        assert entry.status == "failed_retryable"
        assert entry.lease_token is None

        # Simulate post-dispatch crash ('dispatching') -> uncertain_dispatch, keeps dispatch_attempt_id
        attempt_id = uuid.uuid4()
        entry.status = "dispatching"
        entry.dispatch_attempt_id = attempt_id
        entry.dispatch_started_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        entry.lease_token = "tok-post"
        entry.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db_session.commit()

        assert worker.recover_expired_leases(db_session) == 1
        db_session.refresh(entry)
        assert entry.status == "uncertain_dispatch"
        assert entry.lease_token is None
        assert entry.dispatch_attempt_id == attempt_id

        # Mismatched attempt_id MUST NOT promote uncertain_dispatch
        res_bad = worker.finalize_dispatch_result(
            db_session,
            outbox_id=entry.id,
            conversation_id=convo.id,
            lease_token="tok-post",
            dispatch_attempt_id=uuid.uuid4(),
            outcome="succeeded",
        )
        assert res_bad == "writeback_stale_dispatch_attempt_ignored"
        db_session.refresh(entry)
        assert entry.status == "uncertain_dispatch"

        # Matching dispatch_attempt_id late 2xx promotes uncertain_dispatch -> succeeded
        res_ok = worker.finalize_dispatch_result(
            db_session,
            outbox_id=entry.id,
            conversation_id=convo.id,
            lease_token="tok-post",
            dispatch_attempt_id=attempt_id,
            outcome="succeeded",
        )
        assert res_ok == "late_confirmed_succeeded"
        db_session.refresh(entry)
        assert entry.status == "succeeded"

        # Never overwrite already-succeeded/cancelled row on duplicate late 2xx
        res_dup = worker.finalize_dispatch_result(
            db_session,
            outbox_id=entry.id,
            conversation_id=convo.id,
            lease_token="tok-post",
            dispatch_attempt_id=attempt_id,
            outcome="succeeded",
        )
        assert res_dup == "writeback_late_completion_after_resolution"


@pytest.mark.asyncio
async def test_overall_http_deadline_transitions_to_uncertain_dispatch(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, ndr_id="NDR_DL", awb="AWB_DL", state="writeback_queued")
    entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "evening", "note": ""},
    )

    posts = 0

    class SlowClient(TMSClient):
        async def schedule_reattempt(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal posts
            posts += 1
            await asyncio.sleep(0.5)
            return {"ok": True}

    async with SlowClient(
        base_url="https://tms.test",
        api_key="k",
        max_retries=0,
        rate_limiter=PriorityRateLimiter(25),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    ) as client:
        worker = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=0.05)
        summary = await worker.process_batch(db_session)
        assert summary.uncertain == 1
        assert posts == 1

    db_session.refresh(entry)
    assert entry.status == "uncertain_dispatch"
    assert entry.last_error == "dispatch_deadline_exceeded"
    assert entry.dispatch_attempt_id is not None


# ---------------------------------------------------------------------------
# 4. Takeover blocking, closed/resolved guards, resume, and auto-escalation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("blocking_status", ["processing", "dispatching", "uncertain_dispatch"])
def test_takeover_blocked_409_during_inflight_or_uncertain_write(
    db_session: Session,
    crypto_service: PIICryptoService,
    monkeypatch: pytest.MonkeyPatch,
    blocking_status: str,
) -> None:
    ndr, convo = _seed(db_session, crypto_service, ndr_id=f"N_{blocking_status}", awb=f"A_{blocking_status}")
    entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "morning", "note": ""},
    )
    entry.status = blocking_status
    db_session.commit()

    tok = "op-1-tok"
    client = _make_client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            ops_operator_credentials_json=_make_creds_json([("op-1", "ops_agent", tok)]),
        ),
    )
    r = client.post(
        f"/api/ops/conversations/{convo.id}/takeover",
        json={},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r.status_code == 409
    db_session.refresh(convo)
    assert convo.control_mode == "ai"


def test_closed_resolved_guards_version_conflict_and_paused_resume(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    tok = "op-1-tok"
    headers = {"Authorization": f"Bearer {tok}"}
    client = _make_client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            ops_operator_credentials_json=_make_creds_json([("op-1", "ops_lead", tok)]),
        ),
    )

    # Closed conversation rejects human reply
    _n_cl, c_cl = _seed(db_session, crypto_service, ndr_id="N_CL", awb="A_CL", state="closed_politely", control_mode="closed")
    assert (
        client.post(
            f"/api/ops/conversations/{c_cl.id}/messages",
            json={"text": "hi"},
            headers=headers,
        ).status_code
        == 409
    )

    # Resolved conversation rejects takeover & release
    _n_rs, c_rs = _seed(db_session, crypto_service, ndr_id="N_RS", awb="A_RS", state="resolved", control_mode="ai")
    assert (
        client.post(
            f"/api/ops/conversations/{c_rs.id}/takeover", json={}, headers=headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/ops/conversations/{c_rs.id}/release", json={}, headers=headers
        ).status_code
        == 409
    )

    # Safe pre_takeover_state restoration & optimistic concurrency 409
    ndr, convo = _seed(db_session, crypto_service, ndr_id="N_PR", awb="A_PR", state="awaiting_confirmation")
    v0 = convo.version
    r_take = client.post(
        f"/api/ops/conversations/{convo.id}/takeover",
        json={"expected_version": v0},
        headers=headers,
    )
    assert r_take.status_code == 200
    assert r_take.json()["pre_takeover_state"] == "awaiting_confirmation"
    assert r_take.json()["assigned_agent_id"] == "op-1"
    assert r_take.json()["version"] == v0 + 1

    # Stale expected_version -> 409
    assert (
        client.post(
            f"/api/ops/conversations/{convo.id}/release",
            json={"expected_version": v0},
            headers=headers,
        ).status_code
        == 409
    )

    # Release restores exact pre_takeover_state without resuming paused_human by default
    r_rel = client.post(
        f"/api/ops/conversations/{convo.id}/release",
        json={"expected_version": v0 + 1},
        headers=headers,
    )
    assert r_rel.status_code == 200
    assert r_rel.json()["state"] == "awaiting_confirmation"
    assert r_rel.json()["control_mode"] == "ai"

    # Paused outbox: expired date cancelled, valid date resumed, superseded cancelled
    valid_date = next_valid_reattempt_dates(datetime(2026, 12, 22, 10, 0, tzinfo=IST))[0].isoformat()
    old_row, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2020-01-02", "slot": "morning", "note": ""},
    )
    old_row.status = "paused_human"
    valid_row, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": valid_date, "slot": "evening", "note": ""},
    )
    valid_row.status = "paused_human"
    db_session.commit()

    ref_dt = datetime(2026, 12, 22, 10, 0, tzinfo=IST)
    res = resume_paused_outbox_rows(db_session, crypto_service, conversation=convo, reference_dt=ref_dt)
    db_session.commit()
    assert res.cancelled == 1
    assert res.resumed == 1
    db_session.refresh(old_row)
    db_session.refresh(valid_row)
    assert old_row.status == "cancelled"
    assert valid_row.status == "pending"


@pytest.mark.asyncio
async def test_legal_opt_out_allowed_during_human_takeover(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, ndr_id="N_OPT_H", awb="A_OPT_H", control_mode="human", state="human_active")
    db_session.add(OptOutRegistry(phone_hash=ndr.customer_phone_hash, ndr_id=ndr.ndr_id, tms_sync_status="pending"))
    db_session.commit()
    entry, created = enqueue_writeback(
        db_session, crypto_service, ndr_event=ndr, conversation=convo, action_type="opt-out", payload={}
    )
    assert created is True
    async with TMSClient(
        base_url="https://tms.test",
        api_key="k",
        max_retries=0,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    ) as client:
        summary = await OutboxWorker(client, crypto_service).process_batch(db_session)
    assert summary.succeeded == 1
    db_session.refresh(entry)
    assert entry.status == "succeeded"


def test_auto_escalation_separates_from_manual_takeover(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    _ndr, convo = _seed(db_session, crypto_service, ndr_id="N_ESC", awb="A_ESC")
    convo.first_contacted_at = t0
    db_session.commit()
    sweeper = ReminderSweeper(reminder_delay_minutes=20, handoff_delay_minutes=20)
    assert sweeper.sweep(db_session, now=t0 + timedelta(minutes=25)).reminded == 1
    assert sweeper.sweep(db_session, now=t0 + timedelta(minutes=50)).escalated == 1
    db_session.refresh(convo)
    assert convo.state == "escalated_no_reply"
    assert convo.assigned_agent_id is None
    assert convo.takeover_source == "no_reply_escalation"
    assert convo.pre_takeover_state == "reminded"


# ---------------------------------------------------------------------------
# 5. Async ownership revalidation after LLM await & eval hook outbox scoping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ai_revalidates_ownership_after_llm_await(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, ndr_id="N_LLM_RACE", awb="A_LLM_RACE")

    class TakeoverDuringLLM(LLMProvider):
        name = "race-mock"
        model = "race-v1"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            # Simulate human taking over mid-await
            convo_row = db_session.get(Conversation, convo.id)
            assert convo_row is not None
            convo_row.control_mode = "human"
            convo_row.state = "human_active"
            convo_row.assigned_agent_id = "human-op"
            convo_row.version += 1
            db_session.commit()
            return LLMResponse(
                intent="reattempt",
                detected_language="en",
                draft_reply="",
                provider=self.name,
                model=self.model,
            )

    orch = ConversationOrchestrator(
        llm_provider=TakeoverDuringLLM(),
        crypto=crypto_service,
        clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
    )
    res = await orch.handle_inbound_message(db_session, ndr, convo, "Maybe later")
    assert res.suppressed is True
    assert res.messages == []
    assert (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="ai_reply_superseded_by_human")
        .count()
        == 1
    )


@pytest.mark.asyncio
async def test_ai_revalidates_ownership_after_pincode_await(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, ndr_id="N_PIN_RACE", awb="A_PIN_RACE", reason_code="ADDRESS_ISSUE")

    def pin_handler(request: httpx.Request) -> httpx.Response:
        convo_row = db_session.get(Conversation, convo.id)
        assert convo_row is not None
        convo_row.control_mode = "human"
        convo_row.state = "human_active"
        convo_row.version += 1
        db_session.commit()
        return httpx.Response(200, json={"serviceable": True})

    async with TMSClient(
        base_url="https://tms.test",
        api_key="k",
        transport=httpx.MockTransport(pin_handler),
    ) as tms_client:
        orch = ConversationOrchestrator(
            llm_provider=MockLLMProvider(),
            crypto=crypto_service,
            pincode_validator=PincodeValidator(tms_client),
            clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
        )
        res = await orch.handle_inbound_message(
            db_session,
            ndr,
            convo,
            "Flat 302 Shanti Apt near SBI ATM pincode 411021",
        )
    assert res.suppressed is True
    assert res.messages == []


def test_eval_hook_outbox_processing_scoped_to_own_conversation(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_eval_key_store()._store.clear()
    enc_key = generate_encryption_key()
    hmac_key = generate_hmac_key()
    local_crypto = PIICryptoService(encryption_key_b64=enc_key, hmac_key=hmac_key)

    # Seed unrelated conversation B with pending outbox row
    ndr_b, convo_b = _seed(db_session, local_crypto, ndr_id="N_B", awb="AWB_B", state="writeback_queued")
    row_b, _ = enqueue_writeback(
        db_session,
        local_crypto,
        ndr_event=ndr_b,
        conversation=convo_b,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "morning", "note": ""},
    )

    posted_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "ndr_id": "N_A",
                            "awb": "AWB_A",
                            "brand": "Plum",
                            "reason_code": "COD_NOT_READY",
                            "courier_remark": "No cash",
                            "attempt_no": 1,
                            "attempted_at": "2026-12-22T09:00:00Z",
                            "payment_mode": "COD",
                            "cod_amount": 400,
                            "customer": {
                                "name": "Asha",
                                "phone": "9876543211",
                                "preferred_language": "en",
                            },
                            "address": {"line1": "1 Test St", "city": "Pune", "pincode": "411021"},
                            "items": [{"sku": "S1", "name": "Cream", "qty": 1}],
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "GET" and request.url.path == "/v1/shipments/AWB_A":
            return httpx.Response(200, json={"awb": "AWB_A", "status": "ndr"})
        if request.method == "POST":
            posted_paths.append(request.url.path)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={})

    monkeypatch.setattr(
        "app.routers.eval_hooks.get_settings",
        lambda: Settings(
            _env_file=None,
            pii_encryption_key=enc_key,
            pii_hmac_key=hmac_key,
            llm_provider="mock",
            tms_base_url="https://tms.eval.test",
        ),
    )
    monkeypatch.setattr(
        "app.routers.eval_hooks._build_tms_client",
        lambda api_key: TMSClient(
            base_url="https://tms.eval.test",
            api_key=api_key,
            max_retries=0,
            transport=httpx.MockTransport(handler),
        ),
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    client = TestClient(app)

    cid = client.post("/api/eval/conversations", json={"awb": "AWB_A", "tms_api_key": "k"}).json()["conversation_id"]
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Can I pay online instead?"})
    r = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
    assert r.status_code == 200
    assert posted_paths == ["/v1/shipments/AWB_A/payment-mode"]

    db_session.refresh(row_b)
    assert row_b.status == "pending"  # Unrelated conversation B was NOT drained!
