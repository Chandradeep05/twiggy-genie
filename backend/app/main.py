"""FastAPI application entrypoint for Twiggy Genie (modular monolith + /mcp)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp

from app.api.health import router as health_router
from app.api.routes_cart import router as cart_router
from app.api.routes_catalog import router as catalog_router
from app.api.routes_chat import router as chat_router
from app.api.routes_eval import router as eval_router
from app.api.routes_orders import router as orders_router
from app.api.routes_profile import router as profile_router
from app.api.routes_restrictions import router as restrictions_router
from app.config import Settings, get_settings
from app.db.session import get_session_factory
from app.logging import RequestIDMiddleware, configure_logging
from app.mcp.auth import MCPAuthASGIMiddleware
from app.mcp.server import create_mcp_server


logger = logging.getLogger("twiggy.app")


class _CORSOuterFastAPI(FastAPI):
    """FastAPI subclass placing RequestID and CORS outside Starlette's ServerErrorMiddleware."""

    def __init__(self, *args: Any, cors_origins: list[str], **kwargs: Any) -> None:
        self._cors_origins = cors_origins
        super().__init__(*args, **kwargs)

    def build_middleware_stack(self) -> ASGIApp:
        app_stack = super().build_middleware_stack()
        with_req_id = RequestIDMiddleware(app_stack)
        return CORSMiddleware(
            with_req_id,
            allow_origins=self._cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )


def create_app(
    *,
    settings_override: Settings | None = None,
    session_factory_provider: Callable[[], Any] = get_session_factory,
) -> FastAPI:
    """Build and configure the FastAPI modular monolith with mounted /mcp server."""
    settings = settings_override or get_settings()
    mcp_server = create_mcp_server(
        settings,
        session_factory_provider=session_factory_provider,
    )
    # Call streamable_http_app() before lifespan starts so session_manager is initialized.
    mcp_starlette = mcp_server.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Configure logging and manage MCP Streamable HTTP session manager lifecycle."""
        configure_logging(settings.log_level)
        async with mcp_server.session_manager.run():
            yield

    app = _CORSOuterFastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Twiggy Genie modular monolith API and Streamable HTTP MCP server.",
        lifespan=lifespan,
        cors_origins=settings.cors_origins_list,
    )

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled_application_error error_type=%s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected internal error occurred.",
                }
            },
        )

    app.include_router(health_router)
    app.include_router(profile_router)
    app.include_router(restrictions_router)
    app.include_router(eval_router)
    app.include_router(catalog_router)
    app.include_router(cart_router)
    app.include_router(orders_router)
    app.include_router(chat_router)

    # Mount root-level MCP Streamable HTTP app AFTER all API routers so /mcp
    # handles POST directly without Starlette's /mcp -> /mcp/ 307 redirect.
    mcp_protected = MCPAuthASGIMiddleware(
        mcp_starlette,
        mcp_path="/mcp",
        settings_provider=(lambda: settings) if settings_override is not None else get_settings,
        session_factory_provider=session_factory_provider,
    )
    app.mount("/", mcp_protected)
    app.state.mcp_server = mcp_server

    return app


app = create_app()
