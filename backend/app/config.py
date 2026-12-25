"""Pydantic Settings-based configuration for Twiggy Genie.

Separates runtime configuration from test configuration and never logs or
hardcodes credentials. Resolves ``backend/.env`` deterministically regardless
of the caller's working directory.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILE = BACKEND_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or backend/.env."""

    model_config = SettingsConfigDict(
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "twiggy-genie-backend"
    app_env: str = "development"
    log_level: str = "INFO"
    port: int = 8000
    cors_origins: str = "http://localhost:3000"

    # Database URLs (supplied via backend/.env or environment; never fabricated)
    database_url: Optional[SecretStr] = Field(default=None)
    migration_database_url: Optional[SecretStr] = Field(default=None)
    test_database_url: Optional[SecretStr] = Field(default=None)
    db_health_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_health_cache_ttl_seconds: float = Field(default=5.0, ge=0.0, le=60.0)

    # Auth / security (validated when auth phase is enabled)
    supabase_url: Optional[str] = None
    supabase_jwt_secret: Optional[SecretStr] = Field(default=None)
    supabase_jwks_url: Optional[str] = None
    token_pepper: Optional[SecretStr] = Field(default=None)
    eval_token_rate_limit_per_min: int = Field(default=10, ge=1)
    # Number of trusted reverse-proxy hops in front of the backend (0 = ignore X-Forwarded-For).
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    # Runtime AI providers (validated when AI phase is enabled)
    gemini_api_key: Optional[SecretStr] = Field(default=None)
    gemini_model: Optional[str] = None
    groq_api_key: Optional[SecretStr] = Field(default=None)
    groq_model: Optional[str] = None
    ai_request_timeout_seconds: int = Field(default=20, ge=1, le=120)
    ai_max_tool_iterations: int = Field(default=8, ge=1, le=20)

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def has_database_url(self) -> bool:
        return bool(self.database_url and self.database_url.get_secret_value().strip())

    def get_database_url_for_psycopg(self) -> Optional[str]:
        """Return a psycopg-compatible DSN without SQLAlchemy driver suffix."""
        if not self.has_database_url:
            return None
        raw = self.database_url.get_secret_value().strip()  # type: ignore[union-attr]
        if raw.startswith("postgresql+psycopg://"):
            return "postgresql://" + raw[len("postgresql+psycopg://") :]
        return raw


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance."""
    return Settings()
