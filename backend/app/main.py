"""FastAPI application entrypoint for Twiggy Genie (Phase 1 foundation)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.health import router as health_router
from app.api.routes_cart import router as cart_router
from app.api.routes_catalog import router as catalog_router
from app.api.routes_eval import router as eval_router
from app.api.routes_orders import router as orders_router
from app.api.routes_profile import router as profile_router
from app.config import get_settings
from app.logging import RequestIDMiddleware, configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Configure logging on application startup (never at module import time)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    yield


def create_app() -> FastAPI:
    """Build and configure the FastAPI modular monolith."""
    settings = get_settings()

    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Phase 1 foundation — DB schema, ingestion, Supabase Auth, profiles, and tokens.",
        lifespan=lifespan,
    )

    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(profile_router)
    app.include_router(eval_router)
    app.include_router(catalog_router)
    app.include_router(cart_router)
    app.include_router(orders_router)

    @app.get("/mcp", include_in_schema=False)
    def mcp_placeholder() -> JSONResponse:
        """Minimal connectivity placeholder. Real Streamable HTTP MCP belongs to Phase 4."""
        return JSONResponse(
            status_code=501,
            content={
                "status": "not_implemented",
                "message": "Streamable HTTP MCP server and 8 mandatory tools are scheduled for Phase 4.",
            },
        )

    return app


app = create_app()
