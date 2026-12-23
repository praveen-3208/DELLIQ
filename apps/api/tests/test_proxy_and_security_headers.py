"""Increment 5C.3 TLS, Trusted Proxy, Security Headers, CORS & HMAC tests.

ZERO live TMS writes and ZERO live OpenAI calls.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _creds_json(token: str = "tok-lead") -> str:
    return json.dumps(
        [{"operator_id": "lead-01", "role": "ops_lead", "token_sha256": _sha256(token)}]
    )


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    *,
    base_url: str = "http://127.0.0.1:8000",
    client_addr: tuple[str, int] = ("172.30.0.10", 43210),
) -> TestClient:
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    monkeypatch.setattr("app.auth.operator_auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.health.get_settings", lambda: settings)
    monkeypatch.setattr("app.routers.webhooks.get_settings", lambda: settings)
    app = create_app()
    return TestClient(app, base_url=base_url, client=client_addr)


def test_trusted_proxy_allows_pinned_ip_with_exact_https_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        trust_proxy_headers=True,
        trusted_proxy_cidrs="172.30.0.10/32",
        ops_operator_credentials_json=_creds_json("tok-lead"),
    )
    client = _make_client(monkeypatch, settings, client_addr=("172.30.0.10", 50000))
    resp = client.get(
        "/api/ops/me",
        headers={"Authorization": "Bearer tok-lead", "X-Forwarded-Proto": "https"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"operator_id": "lead-01", "role": "ops_lead"}
    assert resp.headers.get("Strict-Transport-Security") == "max-age=31536000; includeSubDomains"
    assert resp.headers.get("Cache-Control") == "no-store"


@pytest.mark.parametrize(
    "peer_ip,headers,cidrs,trust_enabled",
    [
        # Untrusted peer (e.g. compromised container / direct bypass) spoofing X-Forwarded-Proto
        ("172.30.0.20", {"X-Forwarded-Proto": "https"}, "172.30.0.10/32", True),
        # Empty TRUSTED_PROXY_CIDRS even when TRUST_PROXY_HEADERS=true
        ("172.30.0.10", {"X-Forwarded-Proto": "https"}, "", True),
        # TRUST_PROXY_HEADERS=false even from pinned IP
        ("172.30.0.10", {"X-Forwarded-Proto": "https"}, "172.30.0.10/32", False),
        # Malformed CIDR fails closed
        ("172.30.0.10", {"X-Forwarded-Proto": "https"}, "invalid-cidr", True),
        # Spoofed / ambiguous comma-separated X-Forwarded-Proto values
        ("172.30.0.10", {"X-Forwarded-Proto": "https, http"}, "172.30.0.10/32", True),
        ("172.30.0.10", {"X-Forwarded-Proto": "http, https"}, "172.30.0.10/32", True),
        ("172.30.0.10", {"X-Forwarded-Proto": "https, https"}, "172.30.0.10/32", True),
        # Plain http value
        ("172.30.0.10", {"X-Forwarded-Proto": "http"}, "172.30.0.10/32", True),
        # Conflicting RFC 7239 Forwarded header alongside X-Forwarded-Proto: https
        (
            "172.30.0.10",
            {"X-Forwarded-Proto": "https", "Forwarded": "for=1.2.3.4;proto=http"},
            "172.30.0.10/32",
            True,
        ),
        # Non-loopback Docker bridge peer in development without trusted proxy
        ("172.18.0.1", {}, "", False),
    ],
)
def test_proxy_spoofing_and_ambiguous_headers_rejected_403(
    monkeypatch: pytest.MonkeyPatch,
    peer_ip: str,
    headers: dict[str, str],
    cidrs: str,
    trust_enabled: bool,
) -> None:
    app_env = "development" if peer_ip == "172.18.0.1" else "production"
    settings = Settings(
        _env_file=None,
        app_env=app_env,
        trust_proxy_headers=trust_enabled,
        trusted_proxy_cidrs=cidrs,
        ops_operator_credentials_json=_creds_json("tok-lead"),
    )
    client = _make_client(monkeypatch, settings, client_addr=(peer_ip, 50000))
    resp = client.get(
        "/api/ops/me",
        headers={"Authorization": "Bearer tok-lead", **headers},
    )
    assert resp.status_code == 403


def test_duplicate_x_forwarded_proto_header_lines_rejected_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        trust_proxy_headers=True,
        trusted_proxy_cidrs="172.30.0.10/32",
        ops_operator_credentials_json=_creds_json("tok-lead"),
    )
    client = _make_client(monkeypatch, settings, client_addr=("172.30.0.10", 50000))
    resp = client.get(
        "/api/ops/me",
        headers=[
            ("Authorization", "Bearer tok-lead"),
            ("X-Forwarded-Proto", "https"),
            ("X-Forwarded-Proto", "http"),
        ],
    )
    assert resp.status_code == 403


def test_testclient_pseudo_host_rejected_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None,
        app_env="development",
        ops_operator_credentials_json=_creds_json("tok-lead"),
    )
    client = _make_client(monkeypatch, settings, client_addr=("testclient", 50000))
    resp = client.get("/api/ops/me", headers={"Authorization": "Bearer tok-lead"})
    assert resp.status_code == 403


def test_security_headers_docs_disabled_and_healthz_exempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.routers.health.check_database_connection", lambda: (True, None))

    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        cors_origins="https://localhost:8443",
        eval_auth_required=True,
        eval_api_key="eval-key-prod",
    )
    prod_client = _make_client(monkeypatch, prod_settings, client_addr=("172.30.0.20", 50000))

    # /healthz remains HTTP 200 on plain internal HTTP (no HTTPS redirect)
    hz = prod_client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json()["status"] == "ok"
    assert hz.headers["X-Content-Type-Options"] == "nosniff"
    assert hz.headers["X-Frame-Options"] == "DENY"
    assert hz.headers["Referrer-Policy"] == "no-referrer"
    assert "camera=()" in hz.headers["Permissions-Policy"]
    assert hz.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    # HSTS omitted on plain HTTP
    assert "Strict-Transport-Security" not in hz.headers

    # Docs disabled in production
    for docs_path in ("/docs", "/redoc", "/openapi.json"):
        assert prod_client.get(docs_path).status_code == 404

    # Eval endpoint fails closed (503) in production if EVAL_API_KEY missing even if bypassed
    no_eval_prod = Settings(
        _env_file=None,
        app_env="production",
        trust_proxy_headers=True,
        trusted_proxy_cidrs="172.30.0.10/32",
        eval_auth_required=False,
        eval_api_key="",
    )
    eval_client = _make_client(monkeypatch, no_eval_prod, client_addr=("172.30.0.10", 50000))
    ev = eval_client.post(
        f"/api/eval/conversations/{uuid.uuid4()}/messages",
        json={"text": "hi"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert ev.status_code == 503
    assert ev.headers.get("Cache-Control") == "no-store"


def test_cors_hardened_no_credentials_no_wildcards(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        cors_origins="https://localhost:8443",
    )
    client = _make_client(monkeypatch, settings)
    preflight = client.options(
        "/api/ops/me",
        headers={
            "Origin": "https://localhost:8443",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("Access-Control-Allow-Origin") == "https://localhost:8443"
    assert preflight.headers.get("Access-Control-Allow-Credentials") is None
    allowed_methods = preflight.headers.get("Access-Control-Allow-Methods", "")
    assert "*" not in allowed_methods
    assert "DELETE" not in allowed_methods
    allowed_headers = preflight.headers.get("Access-Control-Allow-Headers", "")
    assert "*" not in allowed_headers
    assert "Authorization" in allowed_headers

    # Unlisted origin gets no Allow-Origin
    denied = client.options(
        "/api/ops/me",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert denied.headers.get("Access-Control-Allow-Origin") is None


def test_webhook_hmac_preserves_exact_raw_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "test-webhook-secret-5c3"
    settings = Settings(
        _env_file=None,
        app_env="test",
        tms_webhook_secret=secret,
    )
    client = _make_client(monkeypatch, settings)

    # Irregular whitespace proves signature verification hashes exact raw wire bytes
    raw_body = b'{  "event" : "order.other" ,  "data": {}  }'
    sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    ok = client.post(
        "/api/webhooks/tms",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-TMS-Signature": f"sha256={sig}",
        },
    )
    assert ok.status_code == 200
    assert ok.json() == {"status": "ignored", "event": "order.other"}

    # Tampered byte fails 401
    tampered = raw_body.replace(b"order.other", b"order.tampr")
    bad = client.post(
        "/api/webhooks/tms",
        content=tampered,
        headers={
            "Content-Type": "application/json",
            "X-TMS-Signature": f"sha256={sig}",
        },
    )
    assert bad.status_code == 401


def test_disabled_webhook_returns_404_even_with_secret_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "stale-webhook-secret"
    settings = Settings(
        _env_file=None,
        app_env="test",
        tms_webhook_enabled=False,
        tms_webhook_secret=secret,
    )
    client = _make_client(monkeypatch, settings)
    raw_body = b'{"event":"order.other","data":{}}'
    sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    resp = client.post(
        "/api/webhooks/tms",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-TMS-Signature": f"sha256={sig}",
        },
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Webhook endpoint is disabled."


def test_eval_hook_max_length_bounds_reject_oversized_inputs_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None, app_env="test")
    client = _make_client(monkeypatch, settings)

    r_key = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB_TEST_1", "tms_api_key": "k" * 513},
    )
    assert r_key.status_code == 422

    r_text = client.post(
        f"/api/eval/conversations/{uuid.uuid4()}/messages",
        json={"text": "x" * 4001},
    )
    assert r_text.status_code == 422

    # Valid-length request passes validation and reaches handler (404 = missing convo)
    r_valid = client.post(
        f"/api/eval/conversations/{uuid.uuid4()}/messages",
        json={"text": "Deliver tomorrow evening"},
    )
    assert r_valid.status_code == 404
