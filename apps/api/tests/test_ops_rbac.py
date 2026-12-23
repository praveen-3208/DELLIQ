"""Comprehensive Increment 5C.2 Authentication, RBAC & Eval-Key test suite.

ZERO live TMS writes and ZERO live OpenAI calls.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuditEvent, Conversation, NdrEvent, TmsWritebackOutbox
from app.db.session import get_db
from app.main import create_app
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.pii.redactor import redact_log_data
from app.tms.outbox import enqueue_writeback


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _creds_json() -> str:
    return json.dumps(
        [
            {"operator_id": "agent-01", "role": "ops_agent", "token_sha256": _sha256("tok-agent")},
            {"operator_id": "lead-01", "role": "ops_lead", "token_sha256": _sha256("tok-lead")},
            {"operator_id": "admin-01", "role": "admin", "token_sha256": _sha256("tok-admin")},
        ]
    )


def _seed(db: Session, crypto: PIICryptoService) -> tuple[NdrEvent, Conversation, TmsWritebackOutbox]:
    ndr = NdrEvent(
        ndr_id="NDR_RBAC1",
        awb="AWB_RBAC1",
        brand="Plum",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Phone off",
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=499,
        customer_name="Dev",
        customer_phone_enc=crypto.encrypt_text("9876543210"),
        customer_phone_hash=crypto.hash_phone("9876543210"),
        preferred_language="en",
        address_line1_enc=crypto.encrypt_text("12 Secret Lane"),
        city="Pune",
        pincode="411021",
        items=[{"sku": "S1", "name": "Cream", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(
        ndr_event=ndr,
        state="awaiting_reply",
        control_mode="ai",
        detected_language="en",
        first_contacted_at=datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc),
    )
    db.add_all([ndr, convo])
    db.commit()
    outbox, _ = enqueue_writeback(
        db,
        crypto,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "morning", "note": ""},
    )
    outbox.status = "paused_human"
    db.commit()
    return ndr, convo, outbox


def _client(db: Session, monkeypatch: pytest.MonkeyPatch, settings: Settings) -> TestClient:
    monkeypatch.setattr("app.auth.operator_auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.ops.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.eval_hooks.get_settings", lambda: settings)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db)
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _all_ops_requests(cid: str, oid: str) -> list[tuple[str, str, dict | None, set[str]]]:
    """Return (method, path, json_body, allowed_roles) for EVERY /api/ops/* endpoint."""
    return [
        ("GET", "/api/ops/me", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/overview", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/shipments", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/conversations", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", f"/api/ops/conversations/{cid}", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/evaluations/latest", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/cost", None, {"ops_agent", "ops_lead", "admin"}),
        ("GET", "/api/ops/system", None, {"ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/takeover", {}, {"ops_agent", "ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/messages", {"text": "Hello"}, {"ops_agent", "ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/release", {}, {"ops_agent", "ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/outbox/{oid}/reconcile", None, {"ops_agent", "ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/outbox/{oid}/resume", {}, {"ops_lead", "admin"}),
        ("POST", f"/api/ops/conversations/{cid}/outbox/{oid}/cancel", {}, {"ops_lead", "admin"}),
        (
            "POST",
            f"/api/ops/conversations/{cid}/outbox/{oid}/resolve-uncertain",
            {
                "resolution": "mark_applied",
                "reason_code": "tms_timeline_confirmed",
                "operator_verified_in_tms": True,
                "confirm_risk_acknowledged": True,
            },
            {"ops_lead", "admin"},
        ),
    ]


def test_all_ops_endpoints_fail_closed_503_when_unconfigured(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ndr, convo, outbox = _seed(db_session, crypto_service)
    client = _client(
        db_session,
        monkeypatch,
        Settings(_env_file=None, app_env="test", ops_operator_credentials_json=""),
    )
    for method, path, body, _roles in _all_ops_requests(str(convo.id), str(outbox.id)):
        resp = client.request(method, path, json=body)
        assert resp.status_code == 503, f"{method} {path} returned {resp.status_code}"


def test_all_ops_endpoints_reject_missing_and_invalid_tokens_401(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ndr, convo, outbox = _seed(db_session, crypto_service)
    client = _client(
        db_session,
        monkeypatch,
        Settings(_env_file=None, app_env="test", ops_operator_credentials_json=_creds_json()),
    )
    for method, path, body, _roles in _all_ops_requests(str(convo.id), str(outbox.id)):
        r_missing = client.request(method, path, json=body)
        assert r_missing.status_code == 401, f"missing auth: {method} {path} -> {r_missing.status_code}"
        r_bad = client.request(
            method, path, json=body, headers={"Authorization": "Bearer wrong-token"}
        )
        assert r_bad.status_code == 401, f"bad auth: {method} {path} -> {r_bad.status_code}"


def test_all_ops_endpoints_enforce_https_outside_loopback_403(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ndr, convo, outbox = _seed(db_session, crypto_service)
    client = _client(
        db_session,
        monkeypatch,
        Settings(_env_file=None, app_env="production", ops_operator_credentials_json=_creds_json()),
    )
    for method, path, body, _roles in _all_ops_requests(str(convo.id), str(outbox.id)):
        resp = client.request(
            method, path, json=body, headers={"Authorization": "Bearer tok-admin"}
        )
        assert resp.status_code == 403, f"prod HTTP: {method} {path} -> {resp.status_code}"


def test_rbac_role_matrix_and_no_agent_id_spoofing(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ndr, convo, outbox = _seed(db_session, crypto_service)
    settings = Settings(
        _env_file=None,
        app_env="test",
        pii_encryption_key=generate_encryption_key(),
        pii_hmac_key=generate_hmac_key(),
        ops_operator_credentials_json=_creds_json(),
    )
    client = _client(db_session, monkeypatch, settings)
    cid = str(convo.id)
    oid = str(outbox.id)

    # /api/ops/me reflects exact authenticated operator & role
    for tok, expected_id, expected_role in (
        ("tok-agent", "agent-01", "ops_agent"),
        ("tok-lead", "lead-01", "ops_lead"),
        ("tok-admin", "admin-01", "admin"),
    ):
        r = client.get("/api/ops/me", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200
        assert r.json() == {"operator_id": expected_id, "role": expected_role}
        assert tok not in r.text

    # ops_agent forbidden (403) on system, outbox resume, outbox cancel, resolve-uncertain
    agent_hdr = {"Authorization": "Bearer tok-agent"}
    assert client.get("/api/ops/system", headers=agent_hdr).status_code == 403
    assert client.post(f"/api/ops/conversations/{cid}/outbox/{oid}/resume", json={}, headers=agent_hdr).status_code == 403
    assert client.post(f"/api/ops/conversations/{cid}/outbox/{oid}/cancel", json={}, headers=agent_hdr).status_code == 403
    assert (
        client.post(
            f"/api/ops/conversations/{cid}/outbox/{oid}/resolve-uncertain",
            json={
                "resolution": "mark_applied",
                "reason_code": "tms_timeline_confirmed",
                "operator_verified_in_tms": True,
                "confirm_risk_acknowledged": True,
            },
            headers=agent_hdr,
        ).status_code
        == 403
    )

    # ops_agent allowed on takeover / messages / release (and identity derived strictly from token)
    assert client.post(f"/api/ops/conversations/{cid}/takeover", json={}, headers=agent_hdr).status_code == 200
    db_session.refresh(convo)
    assert convo.assigned_agent_id == "agent-01"
    take_audit = (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="human_takeover")
        .one()
    )
    assert take_audit.actor_id == "agent-01"
    assert take_audit.metadata_json["operator_role"] == "ops_agent"

    # ops_agent CANNOT resume paused outbox via release(resume_paused_outbox=True)
    assert (
        client.post(
            f"/api/ops/conversations/{cid}/release",
            json={"resume_paused_outbox": True},
            headers=agent_hdr,
        ).status_code
        == 403
    )

    # Caller-supplied agent_id spoofing rejected (422) on EVERY mutating endpoint
    lead_hdr = {"Authorization": "Bearer tok-lead"}
    for path, extra in (
        (f"/api/ops/conversations/{cid}/takeover", {}),
        (f"/api/ops/conversations/{cid}/release", {}),
        (f"/api/ops/conversations/{cid}/messages", {"text": "hi"}),
        (f"/api/ops/conversations/{cid}/outbox/{oid}/resume", {}),
        (f"/api/ops/conversations/{cid}/outbox/{oid}/cancel", {}),
    ):
        r_spoof = client.post(
            path, json={**extra, "agent_id": "spoofed-admin"}, headers=lead_hdr
        )
        assert r_spoof.status_code == 422, f"spoof not rejected on {path}: {r_spoof.status_code}"

    # ops_lead allowed on /api/ops/system and outbox cancel
    assert client.get("/api/ops/system", headers=lead_hdr).status_code == 200
    r_cancel = client.post(f"/api/ops/conversations/{cid}/outbox/{oid}/cancel", json={}, headers=lead_hdr)
    assert r_cancel.status_code == 200
    assert r_cancel.json()["status"] == "cancelled"
    cancel_audit = (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="writeback_cancelled_by_operator")
        .one()
    )
    assert cancel_audit.actor_id == "lead-01"
    assert cancel_audit.metadata_json["operator_role"] == "ops_lead"


def test_eval_hook_optional_api_key_preserves_contract(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    enc = generate_encryption_key()
    hmac_k = generate_hmac_key()

    # 1. EVAL_AUTH_REQUIRED=True with empty EVAL_API_KEY -> 503 fail closed
    c_fail = _client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            pii_encryption_key=enc,
            pii_hmac_key=hmac_k,
            eval_auth_required=True,
            eval_api_key="",
        ),
    )
    assert (
        c_fail.post(
            f"/api/eval/conversations/{uuid.uuid4()}/messages", json={"text": "hi"}
        ).status_code
        == 503
    )

    # 2. EVAL_API_KEY set -> 401 without key or wrong key; passes auth (404 missing convo) with valid key
    secret_eval_key = "eval-secret-key-xyz"
    c_auth = _client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="test",
            pii_encryption_key=enc,
            pii_hmac_key=hmac_k,
            eval_api_key=secret_eval_key,
        ),
    )
    url = f"/api/eval/conversations/{uuid.uuid4()}/messages"
    assert c_auth.post(url, json={"text": "hi"}).status_code == 401
    assert c_auth.post(url, json={"text": "hi"}, headers={"X-Eval-API-Key": "wrong"}).status_code == 401
    # Passes auth guard and reaches handler (404 = non-existent UUID, JSON contract untouched)
    assert (
        c_auth.post(url, json={"text": "hi"}, headers={"X-Eval-API-Key": secret_eval_key}).status_code
        == 404
    )
    assert (
        c_auth.post(
            url, json={"text": "hi"}, headers={"Authorization": f"Bearer {secret_eval_key}"}
        ).status_code
        == 404
    )

    # 3. Non-loopback HTTP in production rejected (403)
    c_prod = _client(
        db_session,
        monkeypatch,
        Settings(
            _env_file=None,
            app_env="production",
            pii_encryption_key=enc,
            pii_hmac_key=hmac_k,
            eval_api_key=secret_eval_key,
        ),
    )
    assert (
        c_prod.post(url, json={"text": "hi"}, headers={"X-Eval-API-Key": secret_eval_key}).status_code
        == 403
    )

    # 4. Redactor strips eval_api_key & x-eval-api-key
    red = redact_log_data({"eval_api_key": secret_eval_key, "x-eval-api-key": secret_eval_key})
    assert secret_eval_key not in json.dumps(red)
    assert red["eval_api_key"] == "<REDACTED>"
    assert red["x-eval-api-key"] == "<REDACTED>"
