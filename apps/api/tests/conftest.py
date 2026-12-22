"""Shared pytest fixtures for Increment 1 backend tests."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
import app.db.models  # noqa: F401
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key


@pytest.fixture()
def crypto_service() -> PIICryptoService:
    """Ephemeral AES-256-GCM + HMAC-SHA256 service with fresh random keys."""
    return PIICryptoService(
        encryption_key_b64=generate_encryption_key(),
        hmac_key=generate_hmac_key(),
    )


@pytest.fixture()
def db_session() -> Session:
    """Isolated in-memory SQLite session with FK enforcement for ORM & TestClient tests."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
