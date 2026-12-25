"""Health check endpoints with single-flight short-TTL readiness caching."""

from __future__ import annotations

import logging
import threading
import time
from typing import Literal, Optional

import psycopg
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.config import Settings, get_settings

logger = logging.getLogger("twiggy.health")

router = APIRouter(tags=["health"])

DatabaseStatus = Literal["ok", "unconfigured", "unavailable"]

# Short-TTL single-flight readiness cache: prevents both steady-state and
# concurrent cold-start/TTL-expiry DB connection stampedes without hiding outages.
_probe_lock = threading.Lock()
_cached_result: Optional[tuple[float, str, "HealthResponse"]] = None


class LivenessResponse(BaseModel):
    status: Literal["alive"]
    service: str


class HealthResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: str
    environment: str
    database: DatabaseStatus


def reset_readiness_cache() -> None:
    """Clear the cached readiness result (used by tests)."""
    global _cached_result
    with _probe_lock:
        _cached_result = None


def check_database_select_one(dsn: str, timeout_seconds: int = 3) -> bool:
    """Execute a real PostgreSQL SELECT 1 probe with bounded timeout."""
    try:
        with psycopg.connect(
            dsn,
            connect_timeout=timeout_seconds,
            prepare_threshold=None,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                row = cur.fetchone()
                return bool(row and row[0] == 1)
    except Exception:
        # Never log raw DSN, credentials, or internal connection strings.
        logger.warning("database_readiness_probe_failed")
        return False


def _evaluate_readiness(settings: Settings) -> HealthResponse:
    global _cached_result
    dsn = settings.get_database_url_for_psycopg()
    if not dsn:
        return HealthResponse(
            status="not_ready",
            service=settings.app_name,
            environment=settings.app_env,
            database="unconfigured",
        )

    ttl = settings.db_health_cache_ttl_seconds
    if ttl > 0:
        with _probe_lock:
            now = time.monotonic()
            if _cached_result is not None:
                cached_at, cached_dsn, cached_resp = _cached_result
                if cached_dsn == dsn and (now - cached_at) < ttl:
                    return cached_resp.model_copy()

            # Single-flight probe under lock (bounded by connect_timeout).
            db_ok = check_database_select_one(dsn, timeout_seconds=settings.db_health_timeout_seconds)
            result = HealthResponse(
                status="ready" if db_ok else "not_ready",
                service=settings.app_name,
                environment=settings.app_env,
                database="ok" if db_ok else "unavailable",
            )
            _cached_result = (time.monotonic(), dsn, result.model_copy())
            return result

    db_ok = check_database_select_one(dsn, timeout_seconds=settings.db_health_timeout_seconds)
    return HealthResponse(
        status="ready" if db_ok else "not_ready",
        service=settings.app_name,
        environment=settings.app_env,
        database="ok" if db_ok else "unavailable",
    )


@router.get("/health/live", response_model=LivenessResponse)
def health_live(settings: Settings = Depends(get_settings)) -> LivenessResponse:
    """Process liveness probe (does not claim database readiness)."""
    return LivenessResponse(status="alive", service=settings.app_name)


@router.get("/health/ready", response_model=HealthResponse)
def health_ready(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    """Readiness probe verifying PostgreSQL connectivity via SELECT 1."""
    result = _evaluate_readiness(settings)
    if result.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result


@router.get("/health", response_model=HealthResponse)
def health(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    """Overall health endpoint aligned with database readiness."""
    result = _evaluate_readiness(settings)
    if result.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
