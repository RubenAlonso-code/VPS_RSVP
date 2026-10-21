"""HTTP transport entry point.

The application is assembled from small pieces so that the contract workflow has one obvious place to
read: schemas in `schemas.py`, failure shape in `errors.py`, correlation in `middleware.py`, and
deterministic schema generation in `openapi.py`.

The API serves its paths under `/api`, matching the documented `API_BASE_URL`
(`http://localhost:8080/api`) and the documented resource paths (`/api/v1/...`). The reverse proxy
forwards that prefix without stripping it.

`/api/healthz` is deliberately not under `/api/v1`: it is an operational endpoint, not a versioned
product resource. The versioned routes (`/api/v1/...`) start with the authentication endpoints of
F1-01; every one of them resolves its actor through `app.api.security`, which the route-boundary test
enforces.
"""

from __future__ import annotations

from fastapi import Depends, FastAPI

from app.adapters.observability.metrics import MetricsRegistry
from app.adapters.rate_limit import RateLimiter, RateLimiters, api_rate_guard
from app.adapters.runtime import (
    build_assessment_service,
    build_calibration_service,
    build_content_service,
    build_correction_service,
    build_deletion_service,
    build_document_service,
    build_export_service,
    build_identity_service,
    build_ingestion_service,
    build_insights_service,
    build_job_service,
    build_reading_service,
    build_training_service,
    build_upload_service,
)
from app.api.assessment import router as assessment_router
from app.api.auth import router as auth_router
from app.api.calibration import router as calibration_router
from app.api.content import router as content_router
from app.api.documents import router as documents_router
from app.api.errors import register_error_handlers
from app.api.exports import router as export_router
from app.api.health import router as health_router
from app.api.insights import router as insights_router
from app.api.jobs import router as jobs_router
from app.api.metrics import router as metrics_router
from app.api.middleware import RequestIdMiddleware
from app.api.openapi import build_openapi_schema
from app.api.progress import router as progress_router
from app.api.reading import router as reading_router
from app.api.schemas import ErrorEnvelope
from app.api.training import router as training_router
from app.api.uploads import router as uploads_router
from app.application.assessment import AssessmentService
from app.application.calibration import CalibrationService
from app.application.content import ContentService
from app.application.corrections import CorrectionService
from app.application.deletion import DeletionService
from app.application.documents import DocumentService
from app.application.exports import ExportService
from app.application.identity import IdentityService
from app.application.ingestion import IngestionService
from app.application.insights import InsightsService
from app.application.jobs import JobService
from app.application.ports import JobProgressBus
from app.application.reading import ReadingService
from app.application.training import TrainingService
from app.application.uploads import UploadService
from app.settings.config import get_settings

ERROR_ENVELOPE_DESCRIPTION = (
    "Error envelope. Every failure returns this shape, whatever the status code, and it always "
    "carries the request identifier."
)


def _build_progress_bus(redis_url: str) -> JobProgressBus:
    """Compose the process-wide progress bus (package F1-05 scope decision 3).

    A configured, enabled Redis URL wires the Redis Streams bus; anything else keeps delivery in the
    process with the in-memory bus, so unit tests and offline development need no Redis. This mirrors
    the rule `app.adapters.runtime.build_job_service` applies — it lives here so the single bus
    instance can be shared between that composition and the SSE endpoint's application state.
    """
    if redis_url:
        from app.adapters.redis_progress import RedisProgressBus

        return RedisProgressBus(redis_url)
    from app.adapters.memory.progress import InMemoryJobProgressBus

    return InMemoryJobProgressBus()


def create_app(
    identity_service: IdentityService | None = None,
    upload_service: UploadService | None = None,
    job_service: JobService | None = None,
    progress_bus: JobProgressBus | None = None,
    ingestion_service: IngestionService | None = None,
    content_service: ContentService | None = None,
    correction_service: CorrectionService | None = None,
    document_service: DocumentService | None = None,
    deletion_service: DeletionService | None = None,
    export_service: ExportService | None = None,
    reading_service: ReadingService | None = None,
    calibration_service: CalibrationService | None = None,
    assessment_service: AssessmentService | None = None,
    training_service: TrainingService | None = None,
    insights_service: InsightsService | None = None,
) -> FastAPI:
    """Build the API application.

    `identity_service`, `upload_service`, `job_service`, and `progress_bus` are injectable so that
    tests can supply services wired to movable clocks and recording audit logs; the default
    compositions are durable when the matching settings are present and in-memory otherwise, as
    documented in `app.adapters.runtime`.
    """
    settings = get_settings()

    app = FastAPI(
        title="RSVP API",
        description="Adaptive RSVP Learning Platform — API",
        version=settings.api_contract_version,
        # Declared on the application so that the envelope is part of the generated contract for every
        # operation, and so the schema it references is present in components.
        responses={"default": {"model": ErrorEnvelope, "description": ERROR_ENVELOPE_DESCRIPTION}},
        # Global API rate window (F9-01, ADR 0046 D1): dependency-based so 429s flow through the
        # regular error handlers into the standard envelope.
        dependencies=[Depends(api_rate_guard)],
    )

    app.add_middleware(RequestIdMiddleware)
    rate_limiters: RateLimiters | None = None
    if settings.rate_limit_enabled:
        rate_limiters = RateLimiters(
            login_client=RateLimiter(settings.rate_limit_login_per_window, settings.rate_limit_window_seconds),
            login_email=RateLimiter(settings.rate_limit_login_per_window, settings.rate_limit_window_seconds),
            api=RateLimiter(settings.rate_limit_api_per_minute, 60.0),
        )
    app.state.rate_limiters = rate_limiters
    # F9-02 (ADR 0048 D4): process-local counters behind /api/metricsz.
    app.state.metrics = MetricsRegistry()
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(auth_router)
    app.include_router(uploads_router)
    app.include_router(documents_router)
    app.include_router(content_router)
    app.include_router(jobs_router)
    app.include_router(progress_router)
    app.include_router(reading_router)
    app.include_router(calibration_router)
    app.include_router(assessment_router)
    app.include_router(training_router)
    app.include_router(insights_router)
    app.include_router(export_router)
    # Durable when DATABASE_URL is set (Compose always sets it); in-memory otherwise, so unit tests
    # and offline development need no database. See app/adapters/runtime.py and ADR 0011.
    app.state.identity_service = identity_service or build_identity_service(database_url=settings.database_url)
    app.state.upload_service = upload_service or build_upload_service(
        database_url=settings.database_url,
        storage_endpoint=settings.object_storage_endpoint,
        storage_region=settings.object_storage_region,
        storage_bucket=settings.object_storage_bucket,
        storage_access_key=settings.object_storage_access_key,
        storage_secret_key=settings.object_storage_secret_key,
        storage_force_path_style=settings.object_storage_force_path_style,
        storage_presign_ttl_seconds=settings.object_storage_presign_ttl_seconds,
        storage_part_size_bytes=settings.object_storage_part_size_bytes,
        upload_ttl_seconds=settings.upload_ttl_seconds,
        max_upload_bytes=settings.upload_max_bytes,
        dedup_enabled=settings.upload_dedup_enabled,
    )
    # The progress bus is composed once and shared: the job service publishes into it and the SSE
    # endpoint reads from it (package F1-05 scope decision 3), so one instance is installed on the
    # application state and handed to the default service composition. An injected bus wins, as an
    # injected job service does; a Redis URL (when progress is enabled) selects the Redis Streams bus.
    resolved_progress = progress_bus or _build_progress_bus(settings.redis_url if settings.job_progress_enabled else "")
    app.state.progress_bus = resolved_progress

    # The status read goes through the service's `describe_upload` use case (F1-04 scope decision 6):
    # no repository or private attribute is exposed on the application state any more.

    # The job service composes like the others: durable when DATABASE_URL is set, in-memory otherwise
    # (unit tests inject theirs). The enqueue publisher is the process composition's concern — a real
    # broker — so it is built here around the shared Celery app, and the Celery import stays out of
    # every injected-test composition. See app/adapters/runtime.py and app/adapters/celery_publisher.py.
    if job_service is None:
        from app.adapters.celery_publisher import CeleryJobPublisher
        from app.worker import celery_app

        job_service = build_job_service(
            database_url=settings.database_url,
            publisher=CeleryJobPublisher(celery_app),
            default_max_attempts=settings.job_max_attempts,
            progress=resolved_progress,
        )
    app.state.job_service = job_service

    # The ingestion service shares the job service (one authority per process for job state) and the
    # durable/in-memory switches of the other compositions. Canonical persistence (F2-01) has no
    # in-memory half, so a composition without DATABASE_URL installs nothing here and the ingestion
    # endpoints fail loudly at request time — the same honest posture as an unconfigured storage
    # endpoint. `create_app` runs at import with unit-test settings, so this must not raise.
    app.state.ingestion_service = ingestion_service or (
        build_ingestion_service(
            database_url=settings.database_url,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
            max_ingest_bytes=settings.upload_max_bytes,
            jobs=job_service,
        )
        if settings.database_url
        else None
    )

    # The content service is read-only and shares the durability switch: durable when DATABASE_URL is
    # set, absent otherwise (the endpoints fail loudly at request time, like the ingestion ones).
    # An injected service wins, exactly like the other injectable services.
    app.state.content_service = content_service or (
        build_content_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The correction service only enqueues `correct_document` jobs (ADR 0026 D4); execution runs
    # through the ingestion service the worker owns. It shares the durability switch; an injected
    # service wins, exactly like the other injectable services.
    app.state.correction_service = correction_service or (
        build_correction_service(database_url=settings.database_url, jobs=job_service)
        if settings.database_url
        else None
    )

    # The document library service is read-only and shares the durability switch (F3-01); an injected
    # service wins, exactly like the other injectable services.
    app.state.document_service = document_service or (
        build_document_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The reading service shares the durability switch (F3-04); an injected service wins.
    app.state.reading_service = reading_service or (
        build_reading_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The calibration service shares the durability switch (F5-01); an injected service wins.
    app.state.calibration_service = calibration_service or (
        build_calibration_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The assessment service shares the durability switch (F5-02); an injected service wins.
    app.state.assessment_service = assessment_service or (
        build_assessment_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The training service shares the durability switch (F5-03) and reads calibration evidence for
    # the speed guardrail; an injected service wins.
    app.state.training_service = training_service or (
        build_training_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The insights service derives on read (F5-04): it borrows the other stores and keeps no state
    # of its own; an injected service wins.
    app.state.insights_service = insights_service or (
        build_insights_service(database_url=settings.database_url) if settings.database_url else None
    )

    # The deletion service shares the durability switch and the job service. Like ingestion and
    # content, an injected service wins and a composition without DATABASE_URL installs nothing.
    app.state.deletion_service = deletion_service or (
        build_deletion_service(
            database_url=settings.database_url,
            jobs=job_service,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
        )
        if settings.database_url
        else None
    )

    # The export service (F5-06) shares the durability switch, the storage switch, and the job
    # service; an injected service wins.
    app.state.export_service = export_service or (
        build_export_service(
            database_url=settings.database_url,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
            jobs=job_service,
        )
        if settings.database_url
        else None
    )

    app.openapi = lambda: build_openapi_schema(app)  # type: ignore[method-assign]

    return app


app = create_app()
