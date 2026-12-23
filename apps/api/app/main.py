"""FastAPI application entry point for DELLIQ – Intelligent Delivery Rescue."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.auth.operator_auth import validate_operator_credentials_startup
from app.config import get_settings
from app.logging_config import configure_logging
from app.routers import eval_hooks, health, ops, webhooks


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
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "Multilingual, compliance-safe NDR delivery rescue platform "
            "for the Dellivery pilot."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(eval_hooks.router)
    app.include_router(webhooks.router)
    app.include_router(ops.router)

    @app.get("/", tags=["meta"])
    def root() -> dict[str, str]:
        return {
            "service": settings.app_name,
            "version": __version__,
            "status": "running",
            "docs": "/docs",
            "health": "/healthz",
        }

    return app


app = create_app()
