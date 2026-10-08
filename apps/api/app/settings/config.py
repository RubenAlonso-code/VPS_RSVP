"""Validated application settings.

Configuration is read from the environment, which Compose populates per service from `.env`. Every
setting carries an explicit default so that a missing optional value fails as a behaviour, not as a
crash at import time. Required secrets are enforced by Compose (`:?` interpolation), not here.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read once and cached."""

    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    app_env: str = "development"
    app_base_url: str = "http://localhost:8080"
    api_base_url: str = "http://localhost:8080/api"
    log_level: str = "INFO"

    # Version reported as info.version in the OpenAPI document. Bumping it is the explicit act that
    # permits a breaking contract change; see docs/architecture/api-contract.md.
    api_contract_version: str = "0.0.0"

    # Model policy. "disabled" is the only supported mode until Phase 5.
    model_mode: str = "disabled"
    model_daily_budget_usd: float = 0.0

    # Ingestion switches. No consumer exists yet; the first arrives with ingestion.
    ocr_enabled: bool = False
    upload_max_bytes: int = 52428800
    pdf_max_pages: int = 2000

    # Infrastructure endpoints. Not used for readiness in F0-02.
    database_url: str = ""
    redis_url: str = "redis://redis:6379/0"
    celery_broker_url: str = "redis://redis:6379/1"
    celery_result_backend: str = "redis://redis:6379/2"

    # Session cookies. Disabled by default so local plain-HTTP development and the test client work;
    # any deployed environment must set this to true. See app/api/security.py.
    session_cookie_secure: bool = False


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
