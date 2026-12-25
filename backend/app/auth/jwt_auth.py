"""Supabase Auth JWT verification (supports asymmetric JWKS and legacy HS256).

Security invariants:
    - Fails closed if ``supabase_url`` / expected issuer is missing or invalid.
    - Never passes ``issuer=None`` to PyJWT.
    - Validates signature, issuer, expiration, not-before, audience, and alg.
    - Refreshes JWKS once on unknown ``kid`` to handle key rotation cleanly.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient, PyJWKClientError

from app.config import Settings


class InvalidJWTError(Exception):
    """Raised when a credential classified as a JWT fails verification."""


@dataclass(frozen=True)
class VerifiedJWTIdentity:
    user_id: uuid.UUID
    email: Optional[str]


_jwks_clients: dict[str, PyJWKClient] = {}


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = PyJWKClient(jwks_url, cache_keys=True, timeout=5)
        _jwks_clients[jwks_url] = client
    return client


def _resolve_issuer(settings: Settings) -> str:
    """Return canonical Supabase Auth issuer URL or fail closed."""
    if not settings.supabase_url or not settings.supabase_url.strip():
        raise InvalidJWTError("Supabase issuer (SUPABASE_URL) is not configured.")
    base = settings.supabase_url.strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise InvalidJWTError("Supabase issuer (SUPABASE_URL) is invalid.")
    return f"{base}/auth/v1"


def _fetch_signing_key(jwks_url: str, token: str):
    """Fetch signing key from JWKS, retrying once with cache refresh on unknown kid."""
    client = _get_jwks_client(jwks_url)
    try:
        return client.get_signing_key_from_jwt(token).key
    except PyJWKClientError:
        # Handle key rotation: refresh JWKS cache once before failing closed.
        jwk_set = client.get_jwk_set(refresh=True)
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if kid:
            for key in jwk_set.keys:
                if key.key_id == kid:
                    return key.key
        raise InvalidJWTError("Signing key not found in JWKS.")


def looks_like_jwt(token: str) -> bool:
    """Deterministic credential classifier: 3 dot-separated non-empty segments."""
    parts = token.split(".")
    return len(parts) == 3 and all(bool(p) for p in parts)


def verify_supabase_jwt(token: str, settings: Settings) -> VerifiedJWTIdentity:
    """Verify a Supabase Auth JWT via JWKS (preferred) or HS256 secret."""
    expected_issuer = _resolve_issuer(settings)
    jwks_url = settings.supabase_jwks_url or f"{expected_issuer}/.well-known/jwks.json"

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise InvalidJWTError("Malformed JWT header.") from exc

    alg = str(header.get("alg", ""))
    decode_options = {
        "require": ["sub", "exp", "iss"],
        "verify_signature": True,
        "verify_exp": True,
        "verify_nbf": True,
        "verify_iss": True,
        "verify_aud": True,
    }

    try:
        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise InvalidJWTError("HS256 JWT verification is not configured.")
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret.get_secret_value(),
                algorithms=["HS256"],
                audience="authenticated",
                issuer=expected_issuer,
                options=decode_options,
            )
        elif alg in ("ES256", "RS256"):
            signing_key = _fetch_signing_key(jwks_url, token)
            payload = jwt.decode(
                token,
                signing_key,
                algorithms=[alg],
                audience="authenticated",
                issuer=expected_issuer,
                options=decode_options,
            )
        else:
            raise InvalidJWTError("Unsupported JWT signing algorithm.")
    except InvalidJWTError:
        raise
    except Exception as exc:
        raise InvalidJWTError("JWT verification failed.") from exc

    sub = payload.get("sub")
    if not isinstance(sub, str):
        raise InvalidJWTError("JWT missing valid sub claim.")
    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise InvalidJWTError("JWT sub claim is not a valid UUID.") from exc

    email = payload.get("email")
    return VerifiedJWTIdentity(user_id=user_id, email=email if isinstance(email, str) else None)
