"""Database engine and session management (PostgreSQL / psycopg v3).

Configured with ``prepare_threshold=None`` so connections remain compatible
with Supabase Transaction Pooler (PgBouncer) as well as Session Pooler / Direct.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Optional

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker[Session]] = None


def build_engine(database_url: str) -> Engine:
    """Create a bounded-pool SQLAlchemy engine for PostgreSQL."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"prepare_threshold": None},
    )


def get_engine() -> Engine:
    """Return the lazily initialized runtime engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        if not settings.has_database_url:
            raise RuntimeError("DATABASE_URL is not configured.")
        url = settings.database_url.get_secret_value().strip()  # type: ignore[union-attr]
        _engine = build_engine(url)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the lazily initialized session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)
    return _session_factory


def get_session_factory_dep() -> sessionmaker[Session]:
    """FastAPI dependency returning the SQLAlchemy session factory (overridable in tests)."""
    return get_session_factory()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped database session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
