"""Ports the application layer needs, as protocols.

Protocols rather than abstract base classes: an adapter satisfies a port by having the right methods, so
it does not have to import anything from here to be usable. Conformance is checked by the type checker
at the point where an adapter is handed to a use case, which is the only place it matters.

Every datetime crossing these boundaries is timezone-aware UTC. `Clock.now` is the only source of "now"
in the system: a use case that reads the wall clock itself cannot be tested for expiry without waiting.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Protocol

from app.domain.assessment import (
    AssessmentAttempt,
    AssessmentQuestion,
)
from app.domain.calibration import (
    CalibrationProfile,
    CalibrationRun,
    CalibrationTrial,
)
from app.domain.canonical import (
    CanonicalDocument,
    CanonicalNode,
    CanonicalToken,
    CanonicalVersionRecord,
    CanonicalVersionSummary,
)
from app.domain.deletion import DocumentDeletion
from app.domain.export import ActivityExport
from app.domain.identity import PasswordCredential, Session, Tenant, User
from app.domain.ingestion import DocumentProcessing
from app.domain.jobs import Job, JobType
from app.domain.pipeline import PipelineResult
from app.domain.progress import JobProgressEvent
from app.domain.reading import (
    ReadingEvent,
    ReadingPosition,
    ReadingSession,
    ReadingSummary,
)
from app.domain.training import (
    TrainingPlan,
    TrainingSlot,
)
from app.domain.uploads import CommittedPart, Document, ObjectReference, StoredObjectInfo, Upload


class Clock(Protocol):
    """The single source of current time."""

    def now(self) -> datetime:
        """Return the current moment, timezone-aware, in UTC."""
        ...


class IdGenerator(Protocol):
    """Source of opaque external identifiers.

    Opaque means not sequential and not derived from anything: a caller must never be able to infer
    creation order, count, or a neighbour's identifier from one they hold.
    """

    def new_id(self) -> str:
        """Return a new identifier."""
        ...


class PasswordHasher(Protocol):
    """Hashing and verification of account passwords."""

    def hash(self, password: str) -> str:
        """Return an encoded hash for `password`."""
        ...

    def verify(self, password: str, encoded: str) -> bool:
        """Return whether `password` matches `encoded`. Never raises on a malformed hash."""
        ...


class TenantRepository(Protocol):
    """Storage for tenants."""

    def add(self, tenant: Tenant) -> None: ...

    def get(self, tenant_id: str) -> Tenant | None: ...

    def find_by_slug(self, slug: str) -> Tenant | None: ...


class UserRepository(Protocol):
    """Storage for users.

    `find_by_email` is deliberately global rather than tenant-scoped. At this stage an email address
    identifies exactly one account, which keeps login unambiguous without asking the user to choose a
    tenant first. A person belonging to several tenants would need a different model, and is recorded as
    deferred in the package's task document rather than half-implemented here.
    """

    def add(self, user: User) -> None: ...

    def get(self, user_id: str) -> User | None: ...

    def find_by_email(self, email: str) -> User | None: ...

    def list_for_tenant(self, tenant_id: str) -> list[User]: ...


class CredentialRepository(Protocol):
    """Storage for password verifiers.

    Separate from `UserRepository` so that a code path reading users cannot accidentally read a secret,
    and so that listing users never loads one.
    """

    def add(self, credential: PasswordCredential) -> None: ...

    def get_for_user(self, user_id: str) -> PasswordCredential | None: ...

    def save(self, credential: PasswordCredential) -> None: ...


class SessionRepository(Protocol):
    """Storage for sessions.

    Lookups are by the SHA-256 hash of the presented token (CHECK section-1 security finding): the
    plaintext token never reaches storage, so a database or backup leak cannot be replayed.
    """

    def add(self, session: Session) -> None: ...

    def get_by_token_hash(self, token_hash: str) -> Session | None: ...

    def save(self, session: Session) -> None:
        """Persist a change to an existing session, used for revocation."""
        ...

    def revoke_all_for_user(self, user_id: str, revoked_at: datetime) -> int:
        """Revoke every active session of a user and return how many were revoked."""
        ...


class AuditLog(Protocol):
    """The only place a denial reason is written.

    Security-relevant refusals are recorded here with their real reason, because a silent denial is
    impossible to investigate. The same reason must never reach a response: `AuditLog` has no method that
    returns anything, which is the structural half of that guarantee.

    `resource_type` and `resource_id` (package F1-05 scope decision 1) name the resource the record is
    about — `"job"`, `"upload"`, `"document"` — with its opaque identifier, so an operator can follow
    one resource's trail without parsing reasons. Both are optional and default to None for records
    that are not about a single resource (a size-quota denial before an upload exists, for example).
    Implementations that accept free text run `redact_audit_text` over it; the resource fields are
    opaque application-minted ids and need no redaction.
    """

    def record(
        self,
        *,
        action: str,
        outcome: str,
        reason: str,
        actor_user_id: str | None = None,
        tenant_id: str | None = None,
        request_id: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> None: ...


class ObjectStorage(Protocol):
    """Private object storage: multipart uploads, presigned part URLs, streamed reads.

    The verbs are deliberately the S3 multipart vocabulary without being S3's signature: a use case
    says "assemble these parts" and never "call CompleteMultipartUpload". Parts are uploaded by the
    browser directly against a presigned URL, so the API process never holds file bytes (package F1-03:
    no full buffering, ever).

    `bucket` is a parameter of every method rather than a constructor argument of the adapter: the
    adapter is storage-generic, and the bucket is application configuration.

    Presigned URLs are bearer capabilities (plan risk note): lifetimes are short, decided by the caller,
    and nothing in this port returns a URL into a log.
    """

    def create_multipart_upload(self, *, bucket: str, key: str, content_type: str) -> str:
        """Start a server-side multipart upload for `key` and return its storage-assigned id."""
        ...

    def presign_part_put(
        self, *, bucket: str, key: str, part_number: int, storage_upload_id: str, ttl_seconds: int
    ) -> str:
        """Return a short-lived presigned PUT URL for one part of a multipart upload."""
        ...

    def upload_part(
        self,
        *,
        bucket: str,
        key: str,
        part_number: int,
        storage_upload_id: str,
        data: bytes,
    ) -> str:
        """Upload one part's bytes server-side and return the storage-assigned ETag.

        The server-proxied path (F3-06): a browser behind the single-entrypoint proxy cannot reach
        the private storage network, so the API relays the bytes and hands back the ETag the
        completion call must report. Signature-equivalent to the presigned path, one hop more.
        """
        ...

    def complete_multipart_upload(
        self,
        *,
        bucket: str,
        key: str,
        storage_upload_id: str,
        parts: Sequence[CommittedPart],
    ) -> None:
        """Assemble the uploaded parts server-side into the object at `key`."""
        ...

    def abort_multipart_upload(self, *, bucket: str, key: str, storage_upload_id: str) -> None:
        """Abort a multipart upload, discarding its parts. Aborting an unknown upload is not an error."""
        ...

    def head_object(self, *, bucket: str, key: str) -> StoredObjectInfo | None:
        """Return existence and size for an object, or None when it is absent."""
        ...

    def stream_object(self, *, bucket: str, key: str, chunk_size: int) -> Iterator[bytes]:
        """Yield the object's bytes in fixed-size chunks, without ever holding it whole."""
        ...

    def delete_object(self, *, bucket: str, key: str) -> None:
        """Delete one object. Deleting an absent object is not an error."""
        ...

    def delete_prefix(self, *, bucket: str, prefix: str) -> int:
        """Delete every object under `prefix` and return how many were deleted."""
        ...

    def list_keys(self, *, bucket: str, prefix: str) -> Iterator[str]:
        """Yield every object key under `prefix`, in ascending lexicographic order.

        Backup (F9-04) and consistency (F9-04 S4) consume this; it is a full-enumeration verb,
        not a hot-path one, so implementations may paginate rather than batch.
        """
        ...


class DocumentRepository(Protocol):
    """Storage for documents, tenant-scoped on read.

    Lookups take the tenant as well as the identifier so that a use case cannot fetch across the
    isolation boundary by holding the right identifier for the wrong tenant.
    """

    def add(self, document: Document) -> None: ...

    def get(self, tenant_id: str, document_id: str) -> Document | None: ...

    def delete(self, tenant_id: str, document_id: str) -> None:
        """Remove the document row; an already-gone document is a no-op (F2-05 sweep idempotence)."""
        ...

    def list_for_owner(self, tenant_id: str, owner_user_id: str) -> list[Document]:
        """Every document the owner has in the tenant, newest first (F3-01 library)."""
        ...


class UploadRepository(Protocol):
    """Storage for uploads, tenant-scoped on read.

    `list_expired` exists for the lifecycle cleanup job (package F1-03 scope decision 5): only uploads
    still able to receive parts are returned, because a completed, aborted, or expired row needs no
    further cleanup.
    """

    def add(self, upload: Upload) -> None: ...

    def get(self, tenant_id: str, upload_id: str) -> Upload | None: ...

    def save(self, upload: Upload) -> None:
        """Persist a change to an existing upload: status, received bytes, part numbers, completion."""
        ...

    def list_expired(self, *, before: datetime, limit: int) -> list[Upload]: ...

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Delete every upload row of a document; return how many were removed (F2-05 sweep)."""
        ...


class ObjectReferenceRepository(Protocol):
    """Storage for object references."""

    def add(self, reference: ObjectReference) -> None: ...

    def get(self, tenant_id: str, reference_id: str) -> ObjectReference | None: ...

    def find_by_key(self, tenant_id: str, bucket: str, key: str) -> ObjectReference | None: ...

    def find_latest_for_document(self, tenant_id: str, document_id: str) -> ObjectReference | None:
        """Return the newest reference a document owns, or None.

        "Newest" is `created_at` order with the row id as the deterministic tie-breaker: the reference
        the ingestion pipeline reads is the one the last completed upload produced.
        """
        ...

    def find_by_hash(self, tenant_id: str, sha256_hex: str) -> ObjectReference | None:
        """Return one existing reference with this exact digest in the tenant, oldest first.

        The dedup lookup (package F2-05): tenant-scoped on purpose, so matching bytes in another
        tenant are invisible and permissions never merge.
        """
        ...

    def delete_for_document(self, tenant_id: str, document_id: str) -> list[ObjectReference]:
        """Delete every reference of a document in the tenant and return what was removed.

        The caller owns the refcount decision: each returned reference's (bucket, key) must be
        checked for surviving references before the stored object is deleted.
        """
        ...

    def exists_for_key(self, tenant_id: str, bucket: str, key: str) -> bool:
        """Return whether any reference in the tenant still points at this stored object."""
        ...


class DocumentProcessingRepository(Protocol):
    """Storage for the per-document ingestion state machine (package F2-03).

    One row per document, created on the first ingestion request. Reads are tenant-scoped like every
    other document-adjacent repository; the state row carries no content, only the pipeline's state.
    """

    def add(self, processing: DocumentProcessing) -> None: ...

    def get(self, tenant_id: str, document_id: str) -> DocumentProcessing | None: ...

    def save(self, processing: DocumentProcessing) -> None:
        """Persist a guarded transition's new state, declared charset, error, or job link."""
        ...

    def delete(self, tenant_id: str, document_id: str) -> None:
        """Remove the processing row; an already-gone row is a no-op (F2-05 sweep idempotence)."""
        ...


class TextExtractor(Protocol):
    """One format's path from decoded text to a validated canonical document (package F2-03).

    Every format adapter implements this one port; the normalization/tokenization stage behind it is
    shared and never format-specific. `build_document_from_text` validates what it returns, so an
    extractor cannot hand the service a document that fails the F2-01 model's own validators.
    """

    def extract(self, text: str, content_type: str = "text/plain") -> PipelineResult:
        """Turn decoded text into a validated canonical document plus its pipeline report.

        ``content_type`` is the upload's declared media type (ADR 0021); the default keeps the
        plain-text path the zero-argument call it always was.
        """
        ...


class BinaryExtractor(Protocol):
    """One container format's path from integrity-verified bytes to a canonical document (ADR 0022 D2).

    Binary formats never enter the decode ladder — their bytes are the format, not a text encoding.
    The service hands the whole verified byte sequence over; the adapter owns container safety
    (through the shared archive-safety library) and its own hardened parsing.
    """

    def extract(self, data: bytes, content_type: str) -> PipelineResult:
        """Turn the verified container bytes into a validated canonical document plus its report."""
        ...


class JobRepository(Protocol):
    """Storage for jobs, the authoritative state (package F1-04 scope decision 1).

    Not tenant-scoped on read, unlike the upload repositories: system jobs have no tenant, and
    ownership enforcement for user-facing reads belongs to the use case that resolves the actor. The
    idempotency lookup is the deduplication authority — enqueue asks it before inserting, and the
    storage-level unique index on `(job_type, idempotency_key)` is what makes the answer trustworthy
    under a concurrent enqueue.
    """

    def add(self, job: Job) -> None: ...

    def get(self, job_id: str) -> Job | None: ...

    def find_by_idempotency_key(self, job_type: JobType, idempotency_key: str) -> Job | None: ...

    def save(self, job: Job) -> None:
        """Persist a change to an existing job: a guarded transition's new status and timing."""
        ...


class CanonicalRepository(Protocol):
    """Storage for immutable canonical document versions (package F2-01).

    One row per (document, version): a stored version is never rewritten, only superseded by the next
    version. Version numbers are 1-based and contiguous per document; contiguity is enforced at the
    service level (F2-03 computes `latest + 1`), while storage enforces uniqueness of `(document,
    version)` and the node-token integrity the model requires.

    Session-per-call like every durable adapter here, and duplicate-identical behaviour mirrors the
    other repositories: saving a `(document, version)` pair that already exists raises `ValueError`.
    The `version_id` is an application-minted opaque row identifier; the identity consumers rely on
    is `(version, node stable id, token ordinal)`.
    """

    def save_version(
        self,
        document_id: str,
        document: CanonicalDocument,
        *,
        version_id: str,
        version: int,
        original_sha256: str,
        created_at: datetime,
        quality_state: str | None = None,
        quality_reasons: tuple[str, ...] = (),
    ) -> CanonicalVersionRecord:
        """Persist one canonical version with its nodes and tokens, atomically.

        The derived quality state (ADR 0026 D2) travels with the version; older callers that omit
        it store an honest unknown, which reads back as None/empty.
        """
        ...

    def get_version(self, document_id: str, version: int) -> CanonicalVersionRecord | None:
        """Return the stored version, fully re-validated, or None when it does not exist."""

    def get_version_by_id(self, document_id: str, version_id: str) -> CanonicalVersionRecord | None:
        """Return the version whose row id is `version_id`, fully re-validated, or None (F4-06 D3).

        The `version_id` is the strong ETag: reads pinned by it must survive later versions being
        appended, which a version-number lookup cannot promise.
        """
        ...

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        """Return the highest stored version for a document, or None when there is none."""
        ...

    def tokens_in_range(
        self,
        document_id: str,
        version: int,
        node_stable_id: str,
        *,
        first_ordinal: int,
        last_ordinal: int,
    ) -> tuple[CanonicalToken, ...]:
        """Return a node's tokens with `first_ordinal <= ordinal <= last_ordinal`, in ordinal order.

        The RSVP engine's read path (package F2-04): a reader pages through the document's structure
        and fetches one node's tokens at a time, so a large document never needs a whole-document
        load. Scoped to one node on purpose — token identity is `(node, ordinal)`.
        """
        ...

    def tokens_in_document_order(
        self,
        document_id: str,
        version: int,
    ) -> tuple[CanonicalToken, ...]:
        """Every token of one version in presentation order (F3-03 fixed-RSVP plan input).

        Presentation order is document order: `(span_start, node_stable_id, ordinal)`. The RSVP plan
        must be built from the whole document at once — the player presents it offline — so this is
        a whole-list read by design, bounded by the ingestion size cap.
        """
        ...

    def purge_document(self, document_id: str) -> tuple[int, int]:
        """Delete every version, node, and token of a document; return (versions, tokens) removed.

        Part of the deletion sweep (package F2-05). Idempotent: a document with no versions returns
        (0, 0).
        """
        ...

    def version_summary(self, document_id: str, version: int) -> CanonicalVersionSummary | None:
        """Return a version's identity and counts without its content, or None when absent.

        The manifest read for the range endpoints: the version row's id is the strong ETag, the
        counts bound pagination, and absence is the caller's 404/412 decision.
        """
        ...

    def latest_version_number(self, document_id: str) -> int | None:
        """Return the highest stored version number, or None when the document has no versions."""
        ...

    def has_node(self, document_id: str, version: int, node_stable_id: str) -> bool:
        """Return whether a stable id exists in the version, at any tree depth.

        Lets the token-range endpoint distinguish a real node's empty range (honest) from a missing
        node (a client error).
        """
        ...

    def content_page(
        self,
        document_id: str,
        version: int,
        *,
        after_span_start: int,
        after_stable_id: str,
        limit: int,
    ) -> tuple[CanonicalNode, ...] | None:
        """Return the next page of top-level nodes with subtrees embedded, in document order.

        Document order is `(span_start, stable_id)`, the stable total order over an immutable
        version. `after_*` is the last delivered node's pair; the page is everything strictly
        following it. None when the version does not exist; an empty tuple ends the document.
        """
        ...


class DocumentDeletionRepository(Protocol):
    """Storage for the per-document deletion tombstone (package F2-05).

    One row per document deletion; the row outlives the document it names, so a client can poll the
    deletion's state after the document itself is gone. Reads are tenant-scoped like every other
    document-adjacent repository.
    """

    def add(self, deletion: DocumentDeletion) -> None: ...

    def get(self, tenant_id: str, document_id: str) -> DocumentDeletion | None: ...

    def save(self, deletion: DocumentDeletion) -> None:
        """Persist a transition's new status, report counts, error, and job link."""
        ...


class JobPublisher(Protocol):
    """Delivery of a queued job to the broker that workers consume.

    The message carries the job's opaque id (and its correlation id in headers), never its state: the
    worker loads authoritative state from PostgreSQL when it picks the job up, so a stale or duplicated
    message cannot resurrect a decision the job row has already made.

    `publish` may raise — a broker outage is a real failure. The enqueue use case inserts the job row
    BEFORE calling this (package scope decision 3), so a raise here leaves a visible `queued` row and
    never a phantom job: the caller saw the failure, and a retry of the enqueue collapses onto the same
    row through the idempotency key.
    """

    def publish(self, job: Job) -> None: ...


# The sentinel `JobProgressBus.read` accepts as `after` to replay a job's entire retained history.
# It is below every real stream id: Redis stream ids are numeric, and the in-memory bus's are too,
# so both adapters treat it as "everything still retained".
PROGRESS_STREAM_START = "0"


class JobProgressBus(Protocol):
    """Best-effort, tenant-safe progress delivery for one job's transitions (package F1-05).

    This port is the subscription side of the plan's "authorized SSE" requirement, kept free of HTTP:
    a later SSE endpoint consumes `read`'s event stream and owns authorization, heartbeats, and the
    gap signal. The bus itself carries no tenant knowledge — topics are per job id, and the endpoint
    checks subscription per topic at connect time (package scope decision 4) before ever calling
    `read`.

    **Payload policy.** Events are `JobProgressEvent` values only: job id, type and status vocabulary
    values, attempt count, and a timestamp. There is no free-text field in the event type, so document
    text, credentials, and signed URLs are structurally absent, not merely discouraged.

    **Stream ids.** `publish` returns the stream id the bus assigned — an opaque, per-job monotonic,
    lexicographically increasing string (Redis's `<ms>-<seq>`, the in-memory bus's zero-padded
    counter). Ordering guarantees hold within one job's stream only.

    **`read` contract** (designed for a `Last-Event-ID` consumer):

    - Returns an iterator of `(stream_id, event)` pairs, at most `max_events` of them.
    - `after=None` means live from now: events published after this call started, never history. A
      non-blocking live read therefore yields nothing.
    - `after=PROGRESS_STREAM_START` replays the job's entire retained history (oldest first).
    - `after="<stream id>"` replays events strictly after that id, within the bus's retention.
    - `after` naming an id the bus never saw or has already trimmed raises `JobProgressGap` (from the
      first `next()` on the iterator) instead of guessing a resume point — gap handling is refetch,
      not replay-forever (package scope decision 5).
    - `block_seconds=None` returns only what is retained (or live) right now and stops. A positive
      value keeps following the stream's tail until the deadline expires, yielding new events as they
      are published — the long-poll/SSE tail.
    """

    def publish(self, job_id: str, event: JobProgressEvent) -> str:
        """Append one event to `job_id`'s stream and return the bus-assigned stream id.

        May raise — a broker outage is a real failure — but the JobService treats progress delivery as
        best-effort and never lets a publish failure fail the transition it broadcasts.
        """
        ...

    def read(
        self,
        job_id: str,
        *,
        after: str | None = None,
        block_seconds: float | None = None,
        max_events: int = 100,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        """Yield `(stream_id, event)` pairs per the class-level contract."""
        ...


class ReadingRepository(Protocol):
    """The reading store (F3-04): sessions, per-device positions, and the append-only event log.

    Implementations must honor the idempotence contract: re-ingesting an event already stored
    reports it as a duplicate instead of failing or re-writing it, and events never update.
    """

    def register_session(self, session: ReadingSession) -> None:
        """Insert the session; an existing session id is left untouched (idempotent)."""
        ...

    def ingest_events(
        self,
        events: Sequence[ReadingEvent],
        *,
        recorded_at: datetime,
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Append events, returning `(accepted_ids, duplicate_ids, late_ids)`.

        Dedup is per event id (PK) and per `(device_id, seq)`; `late` marks accepted events whose
        seq did not advance the device's high-water mark at arrival time.
        """
        ...

    def upsert_position(self, position: ReadingPosition) -> None:
        """Set one device's current position on one document (last write wins)."""
        ...

    def get_position(self, document_id: str, device_id: str) -> ReadingPosition | None:
        """Return the device's current position, or None when it has none."""
        ...

    def document_summary(self, document_id: str) -> ReadingSummary:
        """Recompute the derived summary for one document from the event store."""
        ...

    def sessions_for_document(self, document_id: str) -> list[ReadingSession]:
        """All sessions registered for one document (the insights source, F5-04)."""
        ...

    def events_for_document(self, document_id: str) -> list[ReadingEvent]:
        """All append-only events of one document (the insights source, F5-04)."""
        ...

    def positions_for_document(self, document_id: str) -> list[ReadingPosition]:
        """All stored positions of one document, across devices (the export source, F5-06)."""
        ...

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Remove every reading row (sessions, events, positions) of one document; return the count.

        The deletion sweep (F2-05) calls this before the document row goes away: the FK from
        `reading_positions` to `documents` would otherwise make the sweep fail (found by the VS1
        end-to-end journey, package F3-06). Idempotent, like every sweep step.
        """
        ...


class CalibrationRepository(Protocol):
    """The calibration store (F5-01, ADR 0028): runs, trials, and derived profiles.

    Implementations must honor the same keys as the SQL schema: `(run_id, trial_index)` unique for
    trials, `(tenant_id, user_id, language, domain)` unique for profiles, and single-active runs per
    scope (`abandon_active_runs` supersede, never overwrite history).
    """

    def save_run(self, run: CalibrationRun) -> None:
        """Insert the run; the id is server-generated so an insert never collides."""
        ...

    def get_run(self, run_id: str) -> CalibrationRun | None:
        """Return the run, or None when it does not exist (callers scope-check ownership)."""
        ...

    def abandon_active_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        """Mark every in-progress run of the scope abandoned; return how many were superseded."""
        ...

    def delete_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        """Remove every run (and its trials) of the scope; return the count. Reset uses this."""
        ...

    def delete_for_user(self, tenant_id: str, user_id: str) -> int:
        """Remove every run, trial, and profile of the user; return the count (F5-06 wipe)."""
        ...

    def runs_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationRun]:
        """The user's runs across scopes, oldest first (the export source, F5-06)."""
        ...

    def profiles_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationProfile]:
        """The user's profiles across scopes (the export source, F5-06)."""
        ...

    def add_trial(self, trial: CalibrationTrial) -> bool:
        """Insert the trial unless its `(run_id, trial_index)` is taken; False means duplicate."""
        ...

    def trials_of_run(self, run_id: str) -> list[CalibrationTrial]:
        """The run's recorded trials in index order."""
        ...

    def save_profile(self, profile: CalibrationProfile) -> None:
        """Insert or replace the scope's profile (complete/skip overwrite, last write wins)."""
        ...

    def get_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> CalibrationProfile | None:
        """Return the scope's profile, or None when none exists (honest empty)."""
        ...

    def delete_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> bool:
        """Remove the scope's profile; True when a row went away."""
        ...


class AssessmentRepository(Protocol):
    """The assessment store (F5-02, ADR 0029): curated questions and server-scored attempts.

    Implementations must honor the same keys as the SQL schema: question id PK, attempt id PK,
    per-document question lists, and per-user attempt lists; `delete_for_document` removes every
    assessment row of one document so the deletion sweep (F2-05) never trips a foreign key.
    """

    def save_question(self, question: AssessmentQuestion) -> None:
        """Insert the question; the id is server-minted so an insert never collides."""
        ...

    def get_question(self, question_id: str) -> AssessmentQuestion | None:
        """Return the question, or None when it does not exist."""
        ...

    def questions_for_document(self, document_id: str) -> list[AssessmentQuestion]:
        """Every question of one document, regardless of quality or version (callers filter)."""
        ...

    def save_attempt(self, attempt: AssessmentAttempt) -> None:
        """Insert the attempt; re-appeals update the row's status, never its score."""
        ...

    def get_attempt(self, attempt_id: str) -> AssessmentAttempt | None:
        """Return the attempt, or None when it does not exist."""
        ...

    def attempts_for_document(self, document_id: str, user_id: str) -> list[AssessmentAttempt]:
        """One user's attempts on one document, in creation order."""
        ...

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Remove every question and attempt of one document; return the count."""
        ...


class TrainingRepository(Protocol):
    """The training store (F5-03, ADR 0030): one active plan per user and its day slots.

    Implementations must honor the same keys as the SQL schema: plan id PK, `(plan_id, day_index)`
    unique for slots, and `active_plan_of` resolving the user's single active plan.
    """

    def save_plan(self, plan: TrainingPlan) -> None:
        """Insert or replace the plan (status transitions are updates, not new rows)."""
        ...

    def get_plan(self, plan_id: str) -> TrainingPlan | None:
        """Return the plan, or None when it does not exist (callers scope-check ownership)."""
        ...

    def active_plan_of(self, *, tenant_id: str, user_id: str) -> TrainingPlan | None:
        """The user's active plan, or None; creation supersedes by archiving this one."""
        ...

    def save_slot(self, slot: TrainingSlot) -> None:
        """Insert or replace one slot (transitions update the row, never its identity)."""
        ...

    def get_slot(self, plan_id: str, day_index: int) -> TrainingSlot | None:
        """Return one slot, or None when the plan has no such day index."""
        ...

    def slots_of_plan(self, plan_id: str) -> list[TrainingSlot]:
        """The plan's slots in day-index order."""
        ...


class ExportRepository(Protocol):
    """The export store (F5-06, ADR 0033): one honest row per export, outliving its object."""

    def save(self, export: ActivityExport) -> None:
        """Insert or replace the row (status transitions update it, never its identity)."""
        ...

    def get(self, export_id: str) -> ActivityExport | None:
        """Return the row, or None; callers scope-check tenant and ownership."""
        ...

    def for_user(self, tenant_id: str, user_id: str) -> list[ActivityExport]:
        """The user's exports, newest first (their own only — the bundle rule, applied to rows)."""
        ...
