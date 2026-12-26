"""Structured JSON logging with request correlation IDs and secret redaction.

Limitations:
    Regex- and key-based redaction is defense-in-depth only. It cannot detect
    every arbitrary unstructured secret or unknown vendor key format. Never
    intentionally log full request bodies, raw query strings, credentials, or
    sensitive personal data.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Mapping

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

REDACTED = "[REDACTED]"
MAX_REQUEST_ID_LENGTH = 64
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TWIGGY_HANDLER_ATTR = "_twiggy_managed"

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# Lowercase keys whose values must always be redacted.
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "bearer",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "x-api-key",
        "token_pepper",
        "password",
        "passwd",
        "secret",
        "client_secret",
        "supabase_jwt_secret",
        "supabase_service_role_key",
        "gemini_api_key",
        "groq_api_key",
        "database_url",
        "migration_database_url",
        "test_database_url",
        "dsn",
        "address",
        "delivery_address",
    }
)

# Free-text secret/PII patterns.
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9\-._~+/]+=*")
_BASIC_PATTERN = re.compile(r"(?i)\b(basic)\s+[A-Za-z0-9+/=]+")
_COOKIE_HEADER_PATTERN = re.compile(r"(?i)\b((?:set-)?cookie)\s*:\s*[^\r\n]+")
_AUTH_HEADER_PATTERN = re.compile(r"(?i)\b((?:proxy-)?authorization)\s*:\s*[^\r\n]+")
# Greedy up to the LAST '@' before host/port so passwords containing '@', '/', ':' are scrubbed.
_DSN_CREDENTIAL_PATTERN = re.compile(
    r"(postgres(?:ql)?(?:\+[a-z0-9_]+)?://)([^\s:]+):([^\s]+)@([A-Za-z0-9.\-:\[\]]+(?:/[^\s]*)?)"
)
# Bare provider API key formats (no preceding key name required).
_BARE_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    re.compile(r"\bAQ\.[0-9A-Za-z\-_]{20,}(?![0-9A-Za-z\-_])"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsb_(?:secret|publishable)_[A-Za-z0-9\-_]{10,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\btg_[A-Za-z0-9\-_]{20,}\b"),
)
# Includes bare `token`, `access_token`, `refresh_token`, `api_key`, `authorization`, etc.
_KV_SECRET_PATTERN = re.compile(
    r"(?i)\b(token|access[_-]?token|refresh[_-]?token|api[_-]?key|authorization|token[_-]?pepper|password|secret|delivery[_-]?address)\s*([=:])\s*(\"[^\"]*\"|'[^']*'|[^\s,;&\"]+)"
)
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_request_id(raw: str | None) -> str:
    """Validate client X-Request-ID or generate a fresh UUIDv4."""
    if raw is None:
        return str(uuid.uuid4())
    if _CONTROL_CHAR_RE.search(raw):
        return str(uuid.uuid4())
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_REQUEST_ID_LENGTH:
        return str(uuid.uuid4())
    if not _SAFE_REQUEST_ID_RE.fullmatch(candidate):
        return str(uuid.uuid4())
    return candidate


def redact_text(text: str) -> str:
    """Scrub likely secrets, query-string tokens, headers, bare keys, DSNs, and addresses."""
    scrubbed = _DSN_CREDENTIAL_PATTERN.sub(rf"\1{REDACTED}:{REDACTED}@\4", text)
    scrubbed = _AUTH_HEADER_PATTERN.sub(rf"\1: {REDACTED}", scrubbed)
    scrubbed = _COOKIE_HEADER_PATTERN.sub(rf"\1: {REDACTED}", scrubbed)
    scrubbed = _BEARER_PATTERN.sub(rf"\1 {REDACTED}", scrubbed)
    scrubbed = _BASIC_PATTERN.sub(rf"\1 {REDACTED}", scrubbed)
    scrubbed = _JWT_PATTERN.sub(REDACTED, scrubbed)
    for bare_re in _BARE_KEY_PATTERNS:
        scrubbed = bare_re.sub(REDACTED, scrubbed)
    scrubbed = _KV_SECRET_PATTERN.sub(rf"\1\2{REDACTED}", scrubbed)
    return scrubbed


def redact_value(value: Any, key: str | None = None) -> Any:
    """Recursively redact sensitive keys and free-text secret patterns."""
    if key is not None and key.lower() in SENSITIVE_KEYS:
        return REDACTED
    if isinstance(value, Mapping):
        return {str(k): redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class JsonRedactingFormatter(logging.Formatter):
    """Formats log records as single-line JSON with sensitive values redacted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "message": redact_text(record.getMessage()),
        }

        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, Mapping):
            payload["fields"] = redact_value(extra_fields)

        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def _strip_managed_handlers(target: logging.Logger) -> None:
    """Remove only handlers installed by configure_logging (preserves pytest caplog)."""
    target.handlers = [h for h in target.handlers if not getattr(h, _TWIGGY_HANDLER_ATTR, False)]


def _install_managed_handler(target: logging.Logger, handler: logging.Handler, level: str) -> None:
    _strip_managed_handlers(target)
    target.setLevel(level.upper())
    target.addHandler(handler)


def configure_logging(level: str = "INFO") -> None:
    """Idempotently attach the structured JSON redacting formatter.

    Also configures ``uvicorn``, ``uvicorn.error``, and ``uvicorn.access``
    loggers so access/error output cannot bypass redaction, while preserving
    external handlers such as pytest's ``caplog``.
    """
    handler = logging.StreamHandler()
    handler.setFormatter(JsonRedactingFormatter())
    setattr(handler, _TWIGGY_HANDLER_ATTR, True)

    _install_managed_handler(logging.getLogger(), handler, level)

    for uvicorn_logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(uvicorn_logger_name)
        uv_logger.handlers = [
            h for h in uv_logger.handlers if getattr(h, _TWIGGY_HANDLER_ATTR, False)
        ]
        _install_managed_handler(uv_logger, handler, level)
        uv_logger.propagate = False


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Assigns or validates X-Request-ID and logs minimal path-only request metadata."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        req_id = sanitize_request_id(request.headers.get("x-request-id"))
        token = request_id_var.set(req_id)
        logger = logging.getLogger("twiggy.http")
        try:
            response: Response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            # Log path only — never query strings, headers, or request bodies.
            logger.info(
                "http_request",
                extra={
                    "extra_fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": response.status_code,
                    }
                },
            )
            return response
        finally:
            request_id_var.reset(token)
