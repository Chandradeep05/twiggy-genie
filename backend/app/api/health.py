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
SchemaStatus = Literal["ok", "behind", "mismatch", "missing", "unknown"]

EXPECTED_ALEMBIC_HEAD = "0008_clarification_persistence"
REQUIRED_PUBLIC_TABLES: frozenset[str] = frozenset(
    {
        "alembic_version",
        "users",
        "profiles",
        "api_tokens",
        "restaurants",
        "dishes",
        "carts",
        "cart_items",
        "cart_mutations",
        "order_preview_sessions",
        "confirmations",
        "orders",
        "order_items",
        "conversations",
        "conversation_messages",
    }
)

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
    schema_status: SchemaStatus = "unknown"


def reset_readiness_cache() -> None:
    """Clear the cached readiness result (used by tests)."""
    global _cached_result
    with _probe_lock:
        _cached_result = None


def check_database_readiness(dsn: str, timeout_seconds: int = 3) -> tuple[bool, SchemaStatus]:
    """Execute SELECT 1, check Alembic revision, and verify required public tables exist."""
    try:
        with psycopg.connect(
            dsn,
            connect_timeout=timeout_seconds,
            prepare_threshold=None,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                row = cur.fetchone()
                if not (row and row[0] == 1):
                    return False, "unknown"

                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
                present_tables = {r[0] for r in cur.fetchall()}
                if not REQUIRED_PUBLIC_TABLES.issubset(present_tables):
                    logger.warning("schema_readiness_missing_tables")
                    return True, "missing"

                cur.execute("SELECT version_num FROM alembic_version")
                revs = [r[0] for r in cur.fetchall()]
                if len(revs) != 1:
                    logger.warning("schema_readiness_invalid_revision_count count=%d", len(revs))
                    return True, "mismatch"
                rev = revs[0]
                if rev == EXPECTED_ALEMBIC_HEAD:
                    return True, "ok"
                if rev in (
                    "0001_initial_phase1",
                    "0002_phase3_carts",
                    "0003_phase4_orders",
                    "0004_phase4_retention",
                    "0005_phase6_conversations",
                    "0006_p0_safety_and_approval",
                    "0007_enable_rls",
                ):
                    logger.warning("schema_readiness_behind")
                    return True, "behind"
                logger.warning("schema_readiness_unexpected_revision")
                return True, "mismatch"
    except Exception:
        # Never log raw DSN, credentials, or internal connection strings.
        logger.warning("database_readiness_probe_failed")
        return False, "unknown"


def check_database_select_one(dsn: str, timeout_seconds: int = 3) -> bool:
    """Backwards-compatible readiness helper returning True only when DB & schema are ready."""
    db_ok, schema_state = check_database_readiness(dsn, timeout_seconds=timeout_seconds)
    return db_ok and schema_state == "ok"


def _evaluate_readiness(settings: Settings) -> HealthResponse:
    global _cached_result
    dsn = settings.get_database_url_for_psycopg()
    if not dsn:
        return HealthResponse(
            status="not_ready",
            service=settings.app_name,
            environment=settings.app_env,
            database="unconfigured",
            schema_status="unknown",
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
            db_ok, schema_state = check_database_readiness(
                dsn, timeout_seconds=settings.db_health_timeout_seconds
            )
            ready = db_ok and schema_state == "ok"
            result = HealthResponse(
                status="ready" if ready else "not_ready",
                service=settings.app_name,
                environment=settings.app_env,
                database="ok" if db_ok else "unavailable",
                schema_status=schema_state,
            )
            _cached_result = (time.monotonic(), dsn, result.model_copy())
            return result

    db_ok, schema_state = check_database_readiness(
        dsn, timeout_seconds=settings.db_health_timeout_seconds
    )
    ready = db_ok and schema_state == "ok"
    return HealthResponse(
        status="ready" if ready else "not_ready",
        service=settings.app_name,
        environment=settings.app_env,
        database="ok" if db_ok else "unavailable",
        schema_status=schema_state,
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
