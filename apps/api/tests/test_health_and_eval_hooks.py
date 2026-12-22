"""FastAPI health endpoint and reserved mandatory eval hook path tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_root_endpoint() -> None:
    client = TestClient(create_app())
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["health"] == "/healthz"
    assert body["status"] == "running"


def test_healthz_reports_connected_when_db_ok(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.health.check_database_connection",
        lambda: (True, None),
    )
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["llm_provider"] == "mock"
    assert body["database"] == {"connected": True, "error": None}


def test_healthz_reports_degraded_without_crashing_when_db_down(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.health.check_database_connection",
        lambda: (False, "OperationalError"),
    )
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["database"]["connected"] is False
    assert body["database"]["error"] == "OperationalError"


def test_mandatory_eval_hook_paths_are_registered_verbatim() -> None:
    app = create_app()
    openapi_paths = app.openapi()["paths"]
    assert "/api/eval/conversations" in openapi_paths
    assert "post" in openapi_paths["/api/eval/conversations"]
    assert "/api/eval/conversations/{id}/messages" in openapi_paths
    assert "post" in openapi_paths["/api/eval/conversations/{id}/messages"]

    # Request validation enforces required contract fields
    client = TestClient(app)
    r1 = client.post("/api/eval/conversations", json={})
    r2 = client.post("/api/eval/conversations/test-123/messages", json={})
    assert r1.status_code == 422
    assert r2.status_code == 422
