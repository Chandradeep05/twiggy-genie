"""Pydantic Settings-based configuration for Twiggy Genie.

Separates runtime configuration from test configuration and never logs or
hardcodes credentials. Resolves ``backend/.env`` deterministically regardless
of the caller's working directory.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, SecretStr, field_validator, model_validator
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
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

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
    ai_primary_provider: str = "gemini"
    ai_fallback_provider: Optional[str] = "groq"
    gemini_api_key: Optional[SecretStr] = Field(default=None)
    gemini_model: Optional[str] = None
    groq_api_key: Optional[SecretStr] = Field(default=None)
    groq_model: Optional[str] = None
    ai_request_timeout_seconds: int = Field(default=20, ge=1, le=120)
    ai_max_tool_iterations: int = Field(default=8, ge=1, le=20)

    @field_validator("ai_primary_provider")
    @classmethod
    def _validate_ai_primary_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ("gemini", "groq"):
            raise ValueError(f"Unsupported AI_PRIMARY_PROVIDER: {value!r}; expected 'gemini' or 'groq'.")
        return normalized

    @field_validator("ai_fallback_provider")
    @classmethod
    def _validate_ai_fallback_provider(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not normalized:
            return None
        if normalized not in ("gemini", "groq"):
            raise ValueError(f"Unsupported AI_FALLBACK_PROVIDER: {value!r}; expected 'gemini', 'groq', or empty.")
        return normalized

    @model_validator(mode="after")
    def _validate_distinct_ai_providers(self) -> "Settings":
        if (
            self.ai_fallback_provider is not None
            and self.ai_fallback_provider == self.ai_primary_provider
        ):
            raise ValueError(
                "AI_FALLBACK_PROVIDER must differ from AI_PRIMARY_PROVIDER (or be empty to disable fallback)."
            )
        return self

    @staticmethod
    def _is_real_config_value(value: Optional[str]) -> bool:
        if not value:
            return False
        stripped = value.strip()
        if not stripped:
            return False
        upper = stripped.upper()
        return not (upper.startswith("CHANGE_ME") or upper.startswith("UNVERIFIED"))

    def is_provider_configured(self, provider: str) -> bool:
        """Return True iff provider has a non-placeholder API key and model ID."""
        name = provider.strip().lower()
        if name == "gemini":
            key = self.gemini_api_key.get_secret_value() if self.gemini_api_key else None
            return self._is_real_config_value(key) and self._is_real_config_value(self.gemini_model)
        if name == "groq":
            key = self.groq_api_key.get_secret_value() if self.groq_api_key else None
            return self._is_real_config_value(key) and self._is_real_config_value(self.groq_model)
        return False

    # MCP Streamable HTTP DNS rebinding protection (comma-separated Host values).
    # Wildcard '*' is rejected so host validation cannot be globally disabled.
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*,[::1]:*"

    @field_validator("mcp_allowed_hosts")
    @classmethod
    def _validate_mcp_allowed_hosts(cls, value: str) -> str:
        entries = [h.strip() for h in value.split(",") if h.strip()]
        if not entries:
            raise ValueError("MCP_ALLOWED_HOSTS must contain at least one allowed host entry.")
        for host in entries:
            if host == "*":
                raise ValueError("MCP_ALLOWED_HOSTS must not contain bare wildcard '*'.")
            if any(ch.isspace() for ch in host) or "://" in host or "/" in host:
                raise ValueError(f"Malformed MCP_ALLOWED_HOSTS entry: {host!r}")
        return ",".join(entries)

    @property
    def mcp_allowed_hosts_list(self) -> list[str]:
        return [h.strip() for h in self.mcp_allowed_hosts.split(",") if h.strip()]

    @staticmethod
    def _parse_cors_origins(value: str) -> list[str]:
        entries = [
            origin.strip().rstrip("/").lower()
            for origin in value.split(",")
            if origin.strip().rstrip("/")
        ]
        if not entries:
            raise ValueError("CORS_ORIGINS must contain at least one explicit origin.")
        for origin in entries:
            if origin == "*" or "*" in origin:
                raise ValueError(
                    "CORS_ORIGINS must not contain wildcard '*' when credentials are enabled."
                )
            if origin == "null":
                raise ValueError(
                    "CORS_ORIGINS must not allow 'null' origin when credentials are enabled."
                )
        return entries

    @field_validator("cors_origins")
    @classmethod
    def _validate_cors_origins(cls, value: str) -> str:
        return ",".join(cls._parse_cors_origins(value))

    @property
    def cors_origins_list(self) -> list[str]:
        return self._parse_cors_origins(self.cors_origins)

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
