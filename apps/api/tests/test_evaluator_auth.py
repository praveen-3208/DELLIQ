from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from app.main import create_app
from app.config import Settings


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def test_evaluator_endpoint_rejects_missing_token(monkeypatch):
    settings = Settings(
        _env_file=None,
        app_env="test",
        evaluator_token_sha256=_digest("evaluator-secret"),
    )

    monkeypatch.setattr("app.auth.evaluator_auth.get_settings", lambda: settings)

    client = TestClient(create_app(), base_url="http://127.0.0.1")
    response = client.get("/api/evaluator/me")

    assert response.status_code == 401


def test_evaluator_endpoint_accepts_valid_token(monkeypatch):
    settings = Settings(
        _env_file=None,
        app_env="test",
        evaluator_token_sha256=_digest("evaluator-secret"),
    )

    monkeypatch.setattr("app.auth.evaluator_auth.get_settings", lambda: settings)

    client = TestClient(create_app(), base_url="http://127.0.0.1")
    response = client.get(
        "/api/evaluator/me",
        headers={"Authorization": "Bearer evaluator-secret"},
    )

    assert response.status_code == 200
    assert response.json() == {"role": "evaluator"}
    assert response.headers["cache-control"] == "no-store"


def test_evaluator_endpoint_rejects_invalid_token(monkeypatch):
    settings = Settings(
        _env_file=None,
        app_env="test",
        evaluator_token_sha256=_digest("evaluator-secret"),
    )

    monkeypatch.setattr("app.auth.evaluator_auth.get_settings", lambda: settings)

    client = TestClient(create_app(), base_url="http://127.0.0.1")
    response = client.get(
        "/api/evaluator/me",
        headers={"Authorization": "Bearer wrong-secret"},
    )

    assert response.status_code == 401