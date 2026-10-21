"""Runtime adapters: the clock, identifier generation, and identity composition the application uses.

The only dependencies of the identity layer that are not storage. All are ports rather than
module-level calls for the same reason: a use case that reads the wall clock or mints its own
identifiers cannot be tested deterministically, and a use case that knows which store it uses cannot
be composed differently without being rewritten.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import create_engine

from app.adapters.canonical_repos import SqlAlchemyCanonicalRepository
from app.adapters.clamav_scanner import ClamavScanner
from app.adapters.memory.assessment import InMemoryAssessmentRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.adapters.memory.exports import InMemoryExportRepository
from app.adapters.memory.identity import (
    FixedClock,
    InMemoryCredentialRepository,
    InMemorySessionRepository,
    InMemoryTenantRepository,
    InMemoryUserRepository,
)
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.progress import InMemoryJobProgressBus
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.training import InMemoryTrainingRepository
from app.adapters.memory.uploads import (
    InMemoryDocumentDeletionRepository,
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
    InMemoryUploadRepository,
)
from app.adapters.model_gateway import BudgetLedger, DisabledModelAdapter, ModelGatewayService
from app.adapters.observability.audit import DatabaseAuditLog, LoggingAuditLog
from app.adapters.observability.progress import ObservabilityProgressBus
from app.adapters.ocr_engine import OcrOptions
from app.adapters.routing_extractor import BinaryRoutingExtractor, RoutingExtractor
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyAssessmentRepository,
    SqlAlchemyCalibrationRepository,
    SqlAlchemyCredentialRepository,
    SqlAlchemyDocumentDeletionRepository,
    SqlAlchemyDocumentProcessingRepository,
    SqlAlchemyDocumentRepository,
    SqlAlchemyExportRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyObjectReferenceRepository,
    SqlAlchemyReadingRepository,
    SqlAlchemySessionRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyTrainingRepository,
    SqlAlchemyUploadRepository,
    SqlAlchemyUserRepository,
)
from app.adapters.tesseract_ocr_engine import TesseractCliOcrEngine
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
from app.application.jobs import DEFAULT_MAX_ATTEMPTS, JobService
from app.application.ports import (
    AssessmentRepository,
    CalibrationRepository,
    CanonicalRepository,
    DocumentDeletionRepository,
    ExportRepository,
    JobProgressBus,
    JobPublisher,
    ReadingRepository,
    TrainingRepository,
)
from app.application.reading import ReadingService
from app.application.training import TrainingService
from app.application.uploads import (
    DEFAULT_PRESIGN_TTL,
    DEFAULT_STREAM_CHUNK_SIZE,
    UploadService,
)
from app.domain.ai import GatewayMode
from app.settings.config import get_settings


class SystemClock:
    """The real clock, in UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class Uuid4IdGenerator:
    """Random identifiers.

    A version 4 UUID carries no time, no sequence, and no host, so an identifier in a URL reveals nothing
    about when the resource was created or how many exist. Sequential integers would leak both, and a
    version 1 or 7 UUID would leak the creation time. The durable repositories store these values in
    native UUID columns, so this generator is also what makes the storage type correct (package F1-02).
    """

    def new_id(self) -> str:
        return str(uuid4())


def build_identity_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    hasher: Pbkdf2PasswordHasher | None = None,
) -> IdentityService:
    """Compose an identity service, durable when `database_url` is set, in-memory otherwise.

    **Durability switches on `database_url`** (package F1-02 design decision 3): when a PostgreSQL URL
    is provided, the SQLAlchemy repositories and the durable audit log are wired behind the same F1-01
    ports the in-memory adapters implement, and state survives a restart. When it is empty (unit
    tests, offline development), the in-memory adapters remain and **nothing survives a restart of the
    process**. The choice lives here and only here, so callers — including `app.main` — pass the
    setting through and do not know which half they got.

    The engine is synchronous with psycopg 3 per ADR 0011: the ports are synchronous, and FastAPI sync
    endpoints run in the threadpool. One engine is created per composition and shared by every
    repository and the audit log, because connection pools are process-level resources.

    Callers that need deterministic time or a recording audit log inject them; the process composition
    uses the system clock, the structured audit logger, and random identifiers.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()

    engine = create_engine(database_url) if database_url else None
    return IdentityService(
        tenants=SqlAlchemyTenantRepository(engine) if engine else InMemoryTenantRepository(),
        users=SqlAlchemyUserRepository(engine) if engine else InMemoryUserRepository(),
        credentials=(SqlAlchemyCredentialRepository(engine) if engine else InMemoryCredentialRepository()),
        sessions=SqlAlchemySessionRepository(engine) if engine else InMemorySessionRepository(),
        hasher=hasher or Pbkdf2PasswordHasher(),
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
    )


def build_upload_service(
    *,
    database_url: str = "",
    storage_endpoint: str = "",
    storage_region: str = "local",
    storage_bucket: str = "rsvp-private",
    storage_access_key: str = "",
    storage_secret_key: str = "",
    storage_force_path_style: bool = True,
    storage_presign_ttl_seconds: int = 900,
    storage_part_size_bytes: int = 8 * 1024 * 1024,
    upload_ttl_seconds: int = 86400,
    max_upload_bytes: int = 52428800,
    dedup_enabled: bool = False,
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
) -> UploadService:
    """Compose an upload service, durable when `database_url` is set, in-memory otherwise.

    **Storage switches on `storage_endpoint`** (package F1-03): when an S3-compatible endpoint is
    configured, the `S3ObjectStorage` adapter is wired behind the `ObjectStorage` port (boto3 is
    imported only here, so compositions without an endpoint never need it installed). When it is empty
    — local development without Garage, unit tests — the in-memory adapter answers instead, and
    **nothing survives a restart of the process**. The choice lives here and only here, mirroring
    `build_identity_service`, so callers pass settings through and do not know which half they got.

    Durability of the metadata rows (documents, uploads, object references) switches on `database_url`
    exactly as in `build_identity_service`. The two switches are independent on purpose: a composition
    with durable rows and in-memory storage is valid for development, and one with in-memory rows and a
    real bucket is a test configuration, never a production one.

    Callers that need deterministic time or a recording audit log inject them; the process composition
    uses the system clock, the structured audit logger, and random identifiers.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()

    engine = create_engine(database_url) if database_url else None

    if storage_endpoint:
        # Deferred import: boto3 is a runtime-only dependency of this one branch, so a composition
        # without an endpoint (and the hermetic unit suite) never requires it to be installed.
        from app.adapters.s3_storage import S3ObjectStorage

        storage: InMemoryObjectStorage | S3ObjectStorage = S3ObjectStorage(
            endpoint_url=storage_endpoint,
            region=storage_region,
            access_key=storage_access_key,
            secret_key=storage_secret_key,
            force_path_style=storage_force_path_style,
        )
    else:
        storage = InMemoryObjectStorage()

    return UploadService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        uploads=SqlAlchemyUploadRepository(engine) if engine else InMemoryUploadRepository(),
        object_references=(
            SqlAlchemyObjectReferenceRepository(engine) if engine else InMemoryObjectReferenceRepository()
        ),
        storage=storage,
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
        bucket=storage_bucket,
        max_upload_bytes=max_upload_bytes,
        upload_ttl=timedelta(seconds=upload_ttl_seconds),
        presign_ttl=timedelta(seconds=min(storage_presign_ttl_seconds, int(DEFAULT_PRESIGN_TTL.total_seconds()))),
        part_size=storage_part_size_bytes,
        stream_chunk_size=DEFAULT_STREAM_CHUNK_SIZE,
    )


def build_job_service(
    *,
    database_url: str = "",
    publisher: JobPublisher | None = None,
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    default_max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    progress: JobProgressBus | None = None,
    redis_url: str = "",
) -> JobService:
    """Compose a job service, durable when `database_url` is set, in-memory otherwise.

    Durability of the job rows switches on `database_url` exactly as in `build_identity_service` and
    `build_upload_service`: a PostgreSQL URL wires the SQLAlchemy job repository behind the same port
    the in-memory adapter implements, an empty URL keeps everything in the process. The choice lives
    here and only here, so callers pass settings through and do not know which half they got.

    The publisher is injected, not chosen here: the service layer speaks the `JobPublisher` port and
    **no Celery import exists below the adapters** (package F1-04 scope decision 3), so the hermetic
    unit suite composes the in-memory publisher (the default) while the process composition — and any
    caller that wants a real broker — passes a `CeleryJobPublisher` built around its own Celery app.

    **Progress switches on `redis_url`** (package F1-05 scope decision 3): a configured Redis URL wires
    the `RedisProgressBus` (Redis Streams, the adapter imports the redis client only here, so callers
    without a URL never need it installed); an empty URL keeps progress delivery inside the process via
    the in-memory bus. An explicitly injected `progress` bus wins over both, so tests can compose the
    in-memory bus even when a Redis URL is set. Progress delivery is best-effort by contract — the bus
    never becomes a source of truth, so composition choices here cannot affect job correctness.

    Callers that need deterministic time or a recording audit log inject them; the process composition
    uses the system clock, the structured audit logger, and random identifiers.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()

    engine = create_engine(database_url) if database_url else None

    # F9-02 (ADR 0048 D3): every progress broadcast is mirrored as a structured event before the
    # real bus sees it, so a bus failure cannot cost the observability record.
    if progress is not None:
        resolved_progress = ObservabilityProgressBus(progress)
    elif redis_url:
        # Deferred import: compositions without a redis_url (and the hermetic unit suite) never touch
        # the redis client, exactly as the S3 composition defers boto3.
        from app.adapters.redis_progress import RedisProgressBus

        resolved_progress = ObservabilityProgressBus(RedisProgressBus(redis_url))
    else:
        resolved_progress = ObservabilityProgressBus(InMemoryJobProgressBus())

    return JobService(
        jobs=SqlAlchemyJobRepository(engine) if engine else InMemoryJobRepository(),
        publisher=publisher if publisher is not None else InMemoryJobPublisher(),
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
        default_max_attempts=default_max_attempts,
        progress=resolved_progress,
    )


def build_content_service(
    *,
    database_url: str = "",
    canonical: CanonicalRepository | None = None,
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    storage_endpoint: str = "",
    storage_region: str = "local",
    storage_bucket: str = "rsvp-private",
    storage_access_key: str = "",
    storage_secret_key: str = "",
    storage_force_path_style: bool = True,
) -> ContentService:
    """Compose the content service: durable when `database_url` is set, injected otherwise.

    Content is read-only, but source preview (ADR 0026 D3) streams the immutable original from
    object storage, so the composition mirrors `build_ingestion_service`'s storage switch: the S3
    adapter behind the `ObjectStorage` port when an endpoint is configured, in-memory otherwise.
    A composition without `database_url` must inject its own canonical repository, exactly like
    `build_ingestion_service`.
    """
    engine = create_engine(database_url) if database_url else None
    if engine is not None:
        canonical_repo: CanonicalRepository = SqlAlchemyCanonicalRepository(engine)
    elif canonical is not None:
        canonical_repo = canonical
    else:
        raise ValueError(
            "content service requires database_url or an injected canonical repository; "
            "canonical persistence has no in-memory half (package F2-01)"
        )
    if storage_endpoint:
        from app.adapters.s3_storage import S3ObjectStorage

        storage: InMemoryObjectStorage | S3ObjectStorage = S3ObjectStorage(
            endpoint_url=storage_endpoint,
            region=storage_region,
            access_key=storage_access_key,
            secret_key=storage_secret_key,
            force_path_style=storage_force_path_style,
        )
    else:
        storage = InMemoryObjectStorage()
    return ContentService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        canonical=canonical_repo,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
        object_references=(
            SqlAlchemyObjectReferenceRepository(engine) if engine else InMemoryObjectReferenceRepository()
        ),
        storage=storage,
        bucket=storage_bucket,
    )


def build_correction_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    jobs: JobService | None = None,
) -> CorrectionService:
    """Compose the correction service (ADR 0026 D4): idempotent job requests over shared job state.

    The correction request is only an enqueue: execution runs through the same ingestion service
    the worker owns. The job service is injected when available — the worker composition already
    owns one, and sharing it keeps job state authority in exactly one object per process.
    """
    resolved_clock = clock or SystemClock()
    resolved_jobs = (
        jobs if jobs is not None else build_job_service(database_url=database_url, audit=audit, clock=resolved_clock)
    )
    engine = create_engine(database_url) if database_url else None
    return CorrectionService(
        jobs=resolved_jobs,
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), resolved_clock) if engine else LoggingAuditLog())
        ),
    )


def build_document_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
) -> DocumentService:
    """Compose the document library service: durable when `database_url` is set.

    The library is read-only: documents (ownership scope) plus processing rows (the state the UI
    shows). No storage, no canonical dependency, no broker.
    """
    engine = create_engine(database_url) if database_url else None
    return DocumentService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        processing=SqlAlchemyDocumentProcessingRepository(engine) if engine else InMemoryDocumentProcessingRepository(),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
    )


def build_deletion_service(
    *,
    database_url: str = "",
    canonical: CanonicalRepository | None = None,
    deletions: DocumentDeletionRepository | None = None,
    storage_endpoint: str = "",
    storage_region: str = "local",
    storage_bucket: str = "rsvp-private",
    storage_access_key: str = "",
    storage_secret_key: str = "",
    storage_force_path_style: bool = True,
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    jobs: JobService | None = None,
    calibrations: CalibrationRepository | None = None,
) -> DeletionService:
    """Compose a deletion service, durable when `database_url` is set, in-memory otherwise.

    The composition mirrors `build_ingestion_service`: the same storage switch behind the
    `ObjectStorage` port, the same durability switch for the metadata rows, and canonical persistence
    injected when there is no database (a unit-test configuration, never production). The tombstone
    repository is injectable separately so tests can use the in-memory tombstone against the durable
    canonical repository when useful. The job service is injected, not built here, exactly like the
    ingestion composition.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()

    engine = create_engine(database_url) if database_url else None

    if engine is not None:
        canonical_repo: CanonicalRepository = SqlAlchemyCanonicalRepository(engine)
    elif canonical is not None:
        canonical_repo = canonical
    else:
        raise ValueError(
            "deletion service requires database_url or an injected canonical repository; "
            "canonical persistence has no in-memory half (package F2-01)"
        )

    if storage_endpoint:
        from app.adapters.s3_storage import S3ObjectStorage

        storage: InMemoryObjectStorage | S3ObjectStorage = S3ObjectStorage(
            endpoint_url=storage_endpoint,
            region=storage_region,
            access_key=storage_access_key,
            secret_key=storage_secret_key,
            force_path_style=storage_force_path_style,
        )
    else:
        storage = InMemoryObjectStorage()

    resolved_jobs = (
        jobs if jobs is not None else build_job_service(database_url=database_url, audit=audit, clock=resolved_clock)
    )

    return DeletionService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        uploads=SqlAlchemyUploadRepository(engine) if engine else InMemoryUploadRepository(),
        object_references=(
            SqlAlchemyObjectReferenceRepository(engine) if engine else InMemoryObjectReferenceRepository()
        ),
        processing=SqlAlchemyDocumentProcessingRepository(engine) if engine else InMemoryDocumentProcessingRepository(),
        canonical=canonical_repo,
        reading=SqlAlchemyReadingRepository(engine) if engine else InMemoryReadingRepository(),
        assessments=(SqlAlchemyAssessmentRepository(engine) if engine else InMemoryAssessmentRepository()),
        calibrations=(SqlAlchemyCalibrationRepository(engine) if engine else InMemoryCalibrationRepository()),
        deletions=deletions
        if deletions is not None
        else (SqlAlchemyDocumentDeletionRepository(engine) if engine else InMemoryDocumentDeletionRepository()),
        storage=storage,
        jobs=resolved_jobs,
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
        bucket=storage_bucket,
    )


def build_ingestion_service(
    *,
    database_url: str = "",
    canonical: CanonicalRepository | None = None,
    storage_endpoint: str = "",
    storage_region: str = "local",
    storage_bucket: str = "rsvp-private",
    storage_access_key: str = "",
    storage_secret_key: str = "",
    storage_force_path_style: bool = True,
    max_ingest_bytes: int = 52428800,
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    jobs: JobService | None = None,
) -> IngestionService:
    """Compose an ingestion service, durable when `database_url` is set, in-memory otherwise.

    The composition mirrors `build_upload_service` on purpose: the same storage switch (the S3
    adapter behind the `ObjectStorage` port when an endpoint is configured, in-memory otherwise),
    the same durability switch for the metadata rows, and the same deferred boto3 import. Canonical
    persistence (F2-01) deliberately has no in-memory half, so a composition without `database_url`
    must inject its own canonical repository — a unit-test configuration, never production.

    The job service is injected, not built here: the worker composition already owns one (with its
    progress bus and publisher), and sharing it keeps job state authority in exactly one object per
    process. A missing injection composes a default, so the builder stays usable standalone.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()
    # Selective OCR switches (ADR 0025): read once at composition time, applied by the binary router.
    _settings = get_settings()

    engine = create_engine(database_url) if database_url else None

    if engine is not None:
        canonical_repo: CanonicalRepository = SqlAlchemyCanonicalRepository(engine)
    elif canonical is not None:
        canonical_repo = canonical
    else:
        raise ValueError(
            "ingestion requires database_url or an injected canonical repository; "
            "canonical persistence has no in-memory half (package F2-01)"
        )

    if storage_endpoint:
        from app.adapters.s3_storage import S3ObjectStorage

        storage: InMemoryObjectStorage | S3ObjectStorage = S3ObjectStorage(
            endpoint_url=storage_endpoint,
            region=storage_region,
            access_key=storage_access_key,
            secret_key=storage_secret_key,
            force_path_style=storage_force_path_style,
        )
    else:
        storage = InMemoryObjectStorage()

    resolved_jobs = (
        jobs if jobs is not None else build_job_service(database_url=database_url, audit=audit, clock=resolved_clock)
    )

    return IngestionService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        object_references=(
            SqlAlchemyObjectReferenceRepository(engine) if engine else InMemoryObjectReferenceRepository()
        ),
        processing=SqlAlchemyDocumentProcessingRepository(engine) if engine else InMemoryDocumentProcessingRepository(),
        canonical=canonical_repo,
        storage=storage,
        jobs=resolved_jobs,
        extractor=RoutingExtractor(),
        # Selective OCR (ADR 0025 D1): strictly opt-in via settings.ocr_enabled. With the switch
        # off the PDF adapter behaves exactly as F4-04 shipped it.
        binary_extractor=BinaryRoutingExtractor(
            ocr_engine=(TesseractCliOcrEngine(language=_settings.ocr_language) if _settings.ocr_enabled else None),
            ocr_options=OcrOptions(
                enabled=_settings.ocr_enabled,
                language=_settings.ocr_language,
                page_budget=_settings.ocr_page_budget,
                deadline_seconds=_settings.ocr_deadline_seconds,
            ),
        ),
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
        bucket=storage_bucket,
        max_ingest_bytes=max_ingest_bytes,
        # Malware scan (ADR 0027 D3): strictly opt-in via settings.malware_scan_enabled. With the
        # switch off, ingestion is byte-identical to the pre-ADR behavior.
        scanner=(
            ClamavScanner(
                binary=_settings.malware_scan_binary,
                timeout_seconds=_settings.malware_scan_timeout_seconds,
                max_signature_age_hours=_settings.malware_signature_max_age_hours,
            )
            if _settings.malware_scan_enabled
            else None
        ),
    )


def build_reading_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    reading: ReadingRepository | None = None,
) -> ReadingService:
    """Compose the reading service (F3-04): durable when `database_url` is set, in-memory otherwise.

    The reading store is the one F3-04 store with a real in-memory half: the hermetic tests run the
    exact same semantics the SQL implementation guarantees.
    """
    engine = create_engine(database_url) if database_url else None
    return ReadingService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
        reading=reading
        if reading is not None
        else (SqlAlchemyReadingRepository(engine) if engine else InMemoryReadingRepository()),
    )


def build_calibration_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    calibrations: CalibrationRepository | None = None,
) -> CalibrationService:
    """Compose the calibration service (F5-01): durable when `database_url` is set, in-memory otherwise."""
    engine = create_engine(database_url) if database_url else None
    return CalibrationService(
        calibrations=calibrations
        if calibrations is not None
        else (SqlAlchemyCalibrationRepository(engine) if engine else InMemoryCalibrationRepository()),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
    )


def build_assessment_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    assessments: AssessmentRepository | None = None,
) -> AssessmentService:
    """Compose the assessment service (F5-02): durable when `database_url` is set, in-memory otherwise."""
    engine = create_engine(database_url) if database_url else None
    return AssessmentService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        assessments=assessments
        if assessments is not None
        else (SqlAlchemyAssessmentRepository(engine) if engine else InMemoryAssessmentRepository()),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
    )


def build_training_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    plans: TrainingRepository | None = None,
    calibrations: CalibrationRepository | None = None,
) -> TrainingService:
    """Compose the training service (F5-03): durable when `database_url` is set, in-memory otherwise.

    The calibration store is wired with the same durability switch: the speed guardrail (ADR 0030 D5)
    reads its evidence from the user's calibration profile when one exists.
    """
    engine = create_engine(database_url) if database_url else None
    return TrainingService(
        plans=plans
        if plans is not None
        else (SqlAlchemyTrainingRepository(engine) if engine else InMemoryTrainingRepository()),
        calibrations=(
            calibrations
            if calibrations is not None
            else (SqlAlchemyCalibrationRepository(engine) if engine else InMemoryCalibrationRepository())
        ),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
    )


def build_insights_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    reading: ReadingRepository | None = None,
) -> InsightsService:
    """Compose the insights service (F5-04): durable when `database_url` is set, in-memory otherwise.

    Insights derive on read (ADR 0031 D1): the service borrows the document, reading, assessment,
    and canonical stores and keeps no state of its own. The canonical store exists only in the
    durable half, so without an engine the language dimension is honestly absent.
    """
    engine = create_engine(database_url) if database_url else None
    return InsightsService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        reading=reading
        if reading is not None
        else (SqlAlchemyReadingRepository(engine) if engine else InMemoryReadingRepository()),
        assessments=(SqlAlchemyAssessmentRepository(engine) if engine else InMemoryAssessmentRepository()),
        canonical=SqlAlchemyCanonicalRepository(engine) if engine else None,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
    )


def build_export_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    storage_endpoint: str = "",
    storage_region: str = "local",
    storage_bucket: str = "rsvp-private",
    storage_access_key: str = "",
    storage_secret_key: str = "",
    storage_force_path_style: bool = True,
    jobs: JobService | None = None,
    reading: ReadingRepository | None = None,
    calibrations: CalibrationRepository | None = None,
    exports: ExportRepository | None = None,
) -> ExportService:
    """Compose the export service (F5-06): durable when `database_url` is set, in-memory otherwise.

    The storage switch mirrors `build_content_service`: the S3 adapter when an endpoint is
    configured, in-memory otherwise. The export rows have both halves, so the hermetic tests run
    the exact same semantics the SQL implementation guarantees.
    """
    engine = create_engine(database_url) if database_url else None
    if storage_endpoint:
        from app.adapters.s3_storage import S3ObjectStorage

        storage: InMemoryObjectStorage | S3ObjectStorage = S3ObjectStorage(
            endpoint_url=storage_endpoint,
            region=storage_region,
            access_key=storage_access_key,
            secret_key=storage_secret_key,
            force_path_style=storage_force_path_style,
        )
    else:
        storage = InMemoryObjectStorage()
    return ExportService(
        documents=SqlAlchemyDocumentRepository(engine) if engine else InMemoryDocumentRepository(),
        reading=reading
        if reading is not None
        else (SqlAlchemyReadingRepository(engine) if engine else InMemoryReadingRepository()),
        assessments=SqlAlchemyAssessmentRepository(engine) if engine else InMemoryAssessmentRepository(),
        exports=exports
        if exports is not None
        else (SqlAlchemyExportRepository(engine) if engine else InMemoryExportRepository()),
        storage=storage,
        jobs=jobs if jobs is not None else build_job_service(database_url=database_url),
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, Uuid4IdGenerator(), SystemClock()) if engine else LoggingAuditLog())
        ),
        bucket=storage_bucket,
        calibrations=calibrations
        if calibrations is not None
        else (SqlAlchemyCalibrationRepository(engine) if engine else InMemoryCalibrationRepository()),
    )


def build_model_gateway(model_mode: str, daily_budget_usd: float) -> ModelGatewayService:
    """Turn the configured model posture into the policy boundary (F7-01 T5, ADR 0038 D1/D4).

    Disabled keeps the disabled adapter — the product's default posture. Active modes have no
    provider in this package, so they refuse honestly at generation time; the budget ledger is
    always present, fed by settings. An unknown mode string is a configuration error, never a
    silent fallback.
    """
    try:
        mode = GatewayMode(model_mode)
    except ValueError as error:
        raise ValueError(f"unknown model_mode '{model_mode}'") from error
    adapter = DisabledModelAdapter() if mode is GatewayMode.DISABLED else None
    return ModelGatewayService(mode=mode, adapter=adapter, budget=BudgetLedger(daily_budget_usd=daily_budget_usd))
