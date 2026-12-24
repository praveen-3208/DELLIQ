
"""FastAPI application entry point for DELLIQ – Intelligent Delivery Rescue."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.auth.operator_auth import (
    is_trusted_proxy_https,
    validate_operator_credentials_startup,
)
from app.config import get_settings
from app.logging_config import configure_logging
from app.routers import eval_hooks, evaluator, health, ops, webhooks

_DOCS_PATHS: frozenset[str] = frozenset(
    {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_production_secrets()
    settings.validate_llm_config()
    validate_operator_credentials_startup(settings)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    expose_docs = settings.app_env in {"development", "test"}

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "Multilingual, compliance-safe NDR delivery rescue platform "
            "for the Dellivery pilot."
        ),
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Eval-API-Key"],
    )

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request, call_next
    ) -> Response:
        response: Response = await call_next(request)
        active_settings = get_settings()
        path = request.url.path

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )

        if not (
            active_settings.app_env in {"development", "test"}
            and path in _DOCS_PATHS
        ):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'",
            )

        if (
            path.startswith("/api/ops")
            or path.startswith("/api/eval")
            or path.startswith("/api/evaluator")
        ):
            response.headers["Cache-Control"] = "no-store"

        if (
            active_settings.app_env in {"staging", "production"}
            and is_trusted_proxy_https(request, active_settings)
        ):
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )

        return response

    app.include_router(health.router)
    app.include_router(eval_hooks.router)
    app.include_router(evaluator.router)
    app.include_router(webhooks.router)
    app.include_router(ops.router)

    @app.get("/", tags=["meta"])
    def root() -> dict[str, str]:
        payload: dict[str, str] = {
            "service": settings.app_name,
            "version": __version__,
            "status": "running",
            "health": "/healthz",
        }

        if expose_docs:
            payload["docs"] = "/docs"

        return payload

    return app


app = create_app()
