"""Validated application settings.

Configuration is read from the environment, which Compose populates per service from `.env`. Every
setting carries an explicit default so that a missing optional value fails as a behaviour, not as a
crash at import time. Required secrets are enforced by Compose (`:?` interpolation), not here.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import model_validator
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
    # Selective OCR pass (ADR 0025 D4): language, per-document page budget, and the whole pass's
    # wall-clock deadline. Without ocr_enabled the PDF adapter behaves exactly as F4-04 shipped.
    ocr_language: str = "eng"
    ocr_page_budget: int = 16
    ocr_deadline_seconds: float = 60.0
    # Malware scan (ADR 0027 D3): opt-in like OCR. When enabled the policy is fail-closed — a scan
    # that cannot produce a verdict refuses processing. Dev and CI run without the engine.
    malware_scan_enabled: bool = False
    malware_scan_binary: str = "clamscan"
    malware_scan_timeout_seconds: float = 60.0
    # SG-2 R1-signature-freshness: a scan refuses fail-closed when the virus DB is older than
    # this bound (ADR 0027 posture) — never a silent scan with outdated signatures.
    malware_signature_max_age_hours: float = 48.0
    upload_max_bytes: int = 52428800
    # Exact-byte dedup at upload completion (package F2-05). Off by default until proven: when on,
    # identical bytes in the same tenant share one stored object through reference counting.
    upload_dedup_enabled: bool = False
    pdf_max_pages: int = 2000

    # Infrastructure endpoints. Not used for readiness in F0-02.
    database_url: str = ""
    redis_url: str = "redis://redis:6379/0"
    celery_broker_url: str = "redis://redis:6379/1"
    celery_result_backend: str = "redis://redis:6379/2"

    # Asynchronous jobs (package F1-04). Default attempt ceiling for enqueued jobs; a per-type ceiling
    # arrives with the types that need one. Exhausting it lands a job in `dead`, never in a broker-side
    # retry queue (package scope decision 4).
    job_max_attempts: int = 3

    # Realtime progress (package F1-05). Default on: when `redis_url` is set, the runtime composes the
    # Redis Streams progress bus; setting this False forces the in-memory bus (development/tests).
    # Progress is best-effort by contract — job state in PostgreSQL stays the only source of truth.
    job_progress_enabled: bool = True
    # Total time one SSE progress stream stays open (package F1-05). When it elapses the response ends
    # cleanly so the client reconnects with its `Last-Event-ID`; a permanent connection is not a goal,
    # and a bounded one keeps proxies and threadpool slots from being held forever.
    job_progress_stream_deadline_seconds: float = 600.0
    # Quiet-tail interval between heartbeat comment lines (`: heartbeat`) on a progress stream.
    job_progress_heartbeat_seconds: float = 15.0

    # Private object storage (package F1-03, ADR 0006). An empty endpoint means "no object storage is
    # configured": runtime composition then falls back to the in-memory adapter, so local development
    # without Garage and the hermetic unit suite keep working unchanged.
    object_storage_endpoint: str = ""
    object_storage_region: str = "local"
    object_storage_bucket: str = "rsvp-private"
    object_storage_access_key: str = ""
    object_storage_secret_key: str = ""
    object_storage_force_path_style: bool = True
    # Presigned URLs are bearer capabilities (plan risk note): the default is the 15-minute ceiling and
    # must not be raised casually. Never log a presigned URL.
    object_storage_presign_ttl_seconds: int = 900
    # Multipart part size, used to derive how many part URLs an upload starts with. 8 MiB: comfortably
    # above S3's 5 MiB minimum part size, small enough that a failed part retry is cheap.
    object_storage_part_size_bytes: int = 8388608
    # How long an upload stays resumable before the lifecycle cleanup job expires it.
    upload_ttl_seconds: int = 86400

    # Session cookies. Disabled by default so local plain-HTTP development and the test client work;
    # any deployed environment must set this to true. See app/api/security.py.
    session_cookie_secure: bool = False

    # Rate limiting (F9-01, ADR 0046 D1/D2). In-process sliding windows; a shared store for
    # horizontal scale is an operator pending. Login is strict (brute force); the API is generous.
    rate_limit_enabled: bool = True
    rate_limit_login_per_window: int = 10
    rate_limit_window_seconds: float = 900.0
    rate_limit_api_per_minute: int = 240

    @model_validator(mode="after")
    def _production_requires_secure_session_cookie(self) -> Settings:
        """Fail closed on an insecurely configured production environment (F9-03 S4, ADR 0049 D4).

        The default stays False so local plain-HTTP development and the test client keep working;
        a deployed environment serves over TLS, so its session cookie must carry Secure. This is a
        loud refusal at settings construction, not a silent override.
        """
        if self.app_env == "production" and not self.session_cookie_secure:
            raise ValueError(
                "session_cookie_secure must be true when app_env is 'production' — a deployed "
                "environment serves over TLS (ADR 0049 D4)"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
