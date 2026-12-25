"""FastAPI authentication dependencies with deterministic credential classification.

Security rule (DEC-06):
    If a bearer credential is classified as a JWT (3 dot-separated segments)
    and fails verification, immediately return 401 UNAUTHENTICATED.
    NEVER fall through into opaque-token authentication.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.jwt_auth import InvalidJWTError, VerifiedJWTIdentity, looks_like_jwt, verify_supabase_jwt
from app.auth.token_auth import TokenAuthError, verify_opaque_token
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db

AuthMethod = Literal["supabase_jwt", "opaque_token"]


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: uuid.UUID
    auth_method: AuthMethod
    is_eval: bool = False


def _unauthenticated(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "UNAUTHENTICATED", "message": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise _unauthenticated("Missing Authorization header.")
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise _unauthenticated("Invalid Authorization header format.")
    return parts[1]


def get_or_create_supabase_user(db: Session, identity: VerifiedJWTIdentity) -> User:
    """Race-safe lazy user creation for concurrent first-time Supabase logins."""
    user = db.get(User, identity.user_id)
    if user is not None:
        return user

    new_user = User(
        id=identity.user_id,
        email=identity.email,
        auth_provider="supabase",
        is_eval=False,
    )
    db.add(new_user)
    try:
        db.commit()
        return new_user
    except IntegrityError:
        db.rollback()
        existing = db.get(User, identity.user_id)
        if existing is not None:
            return existing
        raise _unauthenticated("User identity conflict; could not initialize account.")


def get_current_user_jwt_only(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    """Authenticate web users strictly via Supabase Auth JWT (no opaque fallthrough)."""
    raw = _extract_bearer(authorization)
    if not looks_like_jwt(raw):
        raise _unauthenticated("Expected a valid Supabase JWT bearer credential.")
    try:
        identity = verify_supabase_jwt(raw, settings)
    except InvalidJWTError as exc:
        raise _unauthenticated(str(exc)) from exc

    user = get_or_create_supabase_user(db, identity)
    return AuthenticatedUser(user_id=user.id, auth_method="supabase_jwt", is_eval=False)


def get_current_user(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    """Deterministic classifier: JWT -> JWT verifier only; non-JWT -> opaque verifier."""
    raw = _extract_bearer(authorization)

    # Strict no-fallthrough branch for JWT-shaped credentials.
    if looks_like_jwt(raw):
        try:
            identity = verify_supabase_jwt(raw, settings)
        except InvalidJWTError as exc:
            raise _unauthenticated(str(exc)) from exc

        user = get_or_create_supabase_user(db, identity)
        return AuthenticatedUser(user_id=user.id, auth_method="supabase_jwt", is_eval=False)

    # Non-JWT credential -> opaque HMAC-SHA256 token verification only.
    try:
        user, _ = verify_opaque_token(db, raw, settings)
    except TokenAuthError as exc:
        raise _unauthenticated(str(exc)) from exc
    return AuthenticatedUser(user_id=user.id, auth_method="opaque_token", is_eval=user.is_eval)
