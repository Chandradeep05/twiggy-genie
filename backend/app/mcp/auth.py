"""Request-scoped bearer authentication middleware for the mounted /mcp ASGI app.

Reuses Phase 1 JWT and opaque HMAC-SHA256 token verification without creating
a second token system or allowing invalid-JWT fallthrough (DEC-06).
"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from typing import Any, Callable, Optional

import anyio
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.auth.dependencies import (
    AuthenticatedUser,
    _extract_bearer,
    get_or_create_supabase_user,
)
from app.auth.jwt_auth import InvalidJWTError, looks_like_jwt, verify_supabase_jwt
from app.auth.token_auth import TokenAuthError, verify_opaque_token
from app.config import Settings, get_settings
from app.db.session import get_session_factory

logger = logging.getLogger("twiggy.mcp.auth")

current_mcp_user: ContextVar[Optional[AuthenticatedUser]] = ContextVar(
    "current_mcp_user", default=None
)


def get_current_mcp_user() -> AuthenticatedUser:
    """Return the authenticated user bound to the current MCP request context."""
    user = current_mcp_user.get()
    if user is None:
        raise RuntimeError("No authenticated MCP user in request context.")
    return user


def authenticate_mcp_header(
    authorization: Optional[str],
    settings: Settings,
    db: Session,
) -> AuthenticatedUser:
    """Validate Authorization header using the canonical Phase 1 classifier.

    Raises HTTPException(401) on missing, malformed, expired, revoked, or invalid
    credentials. Never falls through from JWT failure to opaque-token auth.
    """
    raw = _extract_bearer(authorization)

    if looks_like_jwt(raw):
        try:
            identity = verify_supabase_jwt(raw, settings)
        except InvalidJWTError as exc:
            raise HTTPException(
                status_code=401,
                detail={"code": "UNAUTHENTICATED", "message": str(exc)},
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        user = get_or_create_supabase_user(db, identity)
        return AuthenticatedUser(user_id=user.id, auth_method="supabase_jwt", is_eval=False)

    try:
        user, _ = verify_opaque_token(db, raw, settings)
    except TokenAuthError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHENTICATED", "message": str(exc)},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return AuthenticatedUser(user_id=user.id, auth_method="opaque_token", is_eval=user.is_eval)


async def _send_json_error(
    send: Callable[[dict[str, Any]], Any],
    status_code: int,
    code: str,
    message: str,
    *,
    www_authenticate: bool = False,
) -> None:
    body = json.dumps({"code": code, "message": message}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if www_authenticate:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class MCPAuthASGIMiddleware:
    """ASGI middleware enforcing bearer auth on /mcp and isolating ContextVar state."""

    def __init__(
        self,
        app: Any,
        *,
        mcp_path: str = "/mcp",
        settings_provider: Callable[[], Settings] = get_settings,
        session_factory_provider: Callable[[], Any] = get_session_factory,
    ) -> None:
        self.app = app
        self.mcp_path = mcp_path
        self.settings_provider = settings_provider
        self.session_factory_provider = session_factory_provider

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("path") != self.mcp_path:
            await self.app(scope, receive, send)
            return

        headers = scope.get("headers") or []
        authorization: Optional[str] = None
        for name, value in headers:
            if name.lower() == b"authorization":
                authorization = value.decode("latin-1")
                break

        # Reject missing/malformed bearer headers before touching the DB pool.
        try:
            _extract_bearer(authorization)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            await _send_json_error(
                send,
                exc.status_code,
                str(detail.get("code", "UNAUTHENTICATED")),
                str(detail.get("message", "Authentication required.")),
                www_authenticate=True,
            )
            return

        settings = self.settings_provider()
        try:
            session_factory = self.session_factory_provider()
        except Exception:
            logger.error("mcp_auth_db_unavailable")
            await _send_json_error(
                send,
                503,
                "SERVICE_UNAVAILABLE",
                "Authentication service is temporarily unavailable.",
            )
            return

        def _authenticate_sync() -> AuthenticatedUser:
            db = session_factory()
            try:
                return authenticate_mcp_header(authorization, settings, db)
            finally:
                db.close()

        try:
            auth_user = await anyio.to_thread.run_sync(_authenticate_sync)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            code = str(detail.get("code", "UNAUTHENTICATED"))
            msg = str(detail.get("message", "Authentication required."))
            await _send_json_error(send, exc.status_code, code, msg, www_authenticate=True)
            return
        except Exception as exc:
            logger.error("mcp_auth_unexpected_error error_type=%s", type(exc).__name__)
            await _send_json_error(
                send,
                500,
                "INTERNAL_ERROR",
                "Authentication check failed unexpectedly.",
            )
            return

        token = current_mcp_user.set(auth_user)
        try:
            await self.app(scope, receive, send)
        finally:
            current_mcp_user.reset(token)
