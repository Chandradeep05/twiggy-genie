"""Opaque MCP/evaluation bearer tokens using HMAC-SHA256 + server-side TOKEN_PEPPER.

Never persists or logs plaintext tokens. Supports expiration, revocation,
user binding, and constant-time digest comparison.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import ApiToken, User

TOKEN_PREFIX = "tg_"
DEFAULT_TOKEN_TTL_HOURS = 24 * 7  # 7 days


class TokenAuthError(Exception):
    """Raised when an opaque token is invalid, malformed, expired, or revoked."""


@dataclass(frozen=True)
class IssuedToken:
    token_id: uuid.UUID
    user_id: uuid.UUID
    plaintext_token: str
    expires_at: datetime
    scope: str


def _require_pepper(settings: Settings) -> bytes:
    if not settings.token_pepper or not settings.token_pepper.get_secret_value().strip():
        raise RuntimeError("TOKEN_PEPPER is not configured.")
    return settings.token_pepper.get_secret_value().strip().encode("utf-8")


def generate_opaque_token() -> str:
    """Generate a cryptographically secure random bearer token."""
    return f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def hash_opaque_token(raw_token: str, settings: Settings) -> str:
    """Compute hex HMAC-SHA256 digest of ``raw_token`` using server-side TOKEN_PEPPER."""
    pepper = _require_pepper(settings)
    return hmac.new(pepper, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_api_token(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    scope: str = "eval",
    label: Optional[str] = None,
    ttl_hours: int = DEFAULT_TOKEN_TTL_HOURS,
    now: Optional[datetime] = None,
) -> IssuedToken:
    """Create and persist a hashed opaque token bound to ``user_id``."""
    if scope not in ("mcp", "eval"):
        raise ValueError(f"Invalid token scope: {scope!r}")
    issued_at = now or datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(hours=ttl_hours)

    raw_token = generate_opaque_token()
    digest = hash_opaque_token(raw_token, settings)

    row = ApiToken(
        id=uuid.uuid4(),
        user_id=user_id,
        token_hash=digest,
        label=label,
        scope=scope,
        expires_at=expires_at,
    )
    session.add(row)
    session.flush()

    return IssuedToken(
        token_id=row.id,
        user_id=user_id,
        plaintext_token=raw_token,
        expires_at=expires_at,
        scope=scope,
    )


def verify_opaque_token(
    session: Session,
    raw_token: str,
    settings: Settings,
    *,
    now: Optional[datetime] = None,
) -> tuple[User, ApiToken]:
    """Verify an opaque bearer token against stored HMAC-SHA256 digest."""
    if not raw_token or not raw_token.startswith(TOKEN_PREFIX) or len(raw_token) < 20:
        raise TokenAuthError("Malformed opaque bearer token.")

    candidate_digest = hash_opaque_token(raw_token, settings)
    row = session.execute(
        select(ApiToken).where(ApiToken.token_hash == candidate_digest)
    ).scalar_one_or_none()

    if row is None or not hmac.compare_digest(row.token_hash, candidate_digest):
        raise TokenAuthError("Invalid bearer token.")

    current_time = now or datetime.now(timezone.utc)
    if row.revoked_at is not None:
        raise TokenAuthError("Bearer token has been revoked.")
    if row.expires_at <= current_time:
        raise TokenAuthError("Bearer token has expired.")

    user = session.get(User, row.user_id)
    if user is None:
        raise TokenAuthError("Token owner not found.")

    row.last_used_at = current_time
    session.commit()
    return user, row


def revoke_api_token(
    session: Session,
    token_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    *,
    now: Optional[datetime] = None,
) -> bool:
    """Revoke a token belonging strictly to ``owner_user_id``."""
    row = session.execute(
        select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == owner_user_id)
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = now or datetime.now(timezone.utc)
        session.commit()
    return True
