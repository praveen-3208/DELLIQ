"""Health-check endpoint reporting service and database readiness."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter

from app import __version__
from app.config import get_settings
from app.db.session import check_database_connection

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz() -> dict[str, Any]:
    """Liveness + lightweight PostgreSQL readiness probe."""
    settings = get_settings()
    db_ok, db_error = check_database_connection()
    return {
        "status": "ok" if db_ok else "degraded",
        "service": settings.app_name,
        "version": __version__,
        "environment": settings.app_env,
        "llm_provider": settings.llm_provider,
        "database": {
            "connected": db_ok,
            "error": db_error,
        },
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
