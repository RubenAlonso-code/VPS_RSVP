"""The deletion use cases: request a document's deletion and run the idempotent sweep (F2-05).

Transport-free, like every application service. The request path records the tombstone and enqueues
the `delete_document` job; the run path is one idempotent sweep whose steps tolerate already-deleted
state, so a retry after a partial failure converges instead of corrupting:

1. purge canonical versions, nodes, and tokens,
2. purge the ingestion processing row,
3. delete the document's object references, deleting from storage only the objects whose last
   reference in the tenant just disappeared (reference counting — a shared artifact is never
   deleted prematurely),
4. purge the document's upload rows,
5. delete the document row,
6. finalize the report and mark the tombstone `completed`.

`completed` means live removal is done. Backup expiry is asynchronous and outside this machine's
reach; the report says so (`backups_pending`) rather than pretending the distinction away.

Honest limitation, recorded in ADR 0019: if the process crashes after the reference rows are
deleted but before their storage objects are deleted, the orphaned object is not re-discovered by
a retry (the references that named it are gone). Storage orphan sweeps are a separate concern.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.application.jobs import JobService
from app.application.ports import (
    AssessmentRepository,
    AuditLog,
    CalibrationRepository,
    CanonicalRepository,
    Clock,
    DocumentDeletionRepository,
    DocumentProcessingRepository,
    DocumentRepository,
    IdGenerator,
    ObjectReferenceRepository,
    ObjectStorage,
    ReadingRepository,
    UploadRepository,
)
from app.domain.authorization import Actor
from app.domain.deletion import (
    ActivityDeletionReport,
    DeletionReport,
    DeletionStatus,
    DocumentDeletion,
    assert_transition,
)
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.jobs import Job, JobStatus, is_retry_eligible
from app.domain.uploads import Document

_MAX_ERROR_LENGTH = 500


@dataclass(frozen=True, slots=True)
class RequestedDeletion:
    """The tombstone state after a deletion request: what a client polls."""

    document_id: str
    status: DeletionStatus
    job_id: str | None


class DeletionService:
    """Owns the deletion workflow: tombstone transitions, the sweep, and its report."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        uploads: UploadRepository,
        object_references: ObjectReferenceRepository,
        processing: DocumentProcessingRepository,
        canonical: CanonicalRepository,
        reading: ReadingRepository,
        assessments: AssessmentRepository | None = None,
        calibrations: CalibrationRepository | None = None,
        deletions: DocumentDeletionRepository,
        storage: ObjectStorage,
        jobs: JobService,
        identifiers: IdGenerator,
        clock: Clock,
        audit: AuditLog,
        bucket: str,
    ) -> None:
        self._documents = documents
        self._uploads = uploads
        self._object_references = object_references
        self._processing = processing
        self._canonical = canonical
        self._reading = reading
        # Assessment rows (F5-02) reference the document; when no repository is wired the sweep skips
        # them (composition default None keeps older constructions working).
        self._assessments = assessments
        # Calibration rows (F5-01) are user-level, not per-document; when no repository is wired the
        # activity wipe skips them (same composition-default-None pattern as the assessments).
        self._calibrations = calibrations
        self._deletions = deletions
        self._storage = storage
        self._jobs = jobs
        self._identifiers = identifiers
        self._clock = clock
        self._audit = audit
        self._bucket = bucket

    # ------------------------------------------------------------------ request path

    def request_deletion(self, *, actor: Actor, document_id: str, request_id: str | None = None) -> RequestedDeletion:
        """Record a tombstone for an owned document and enqueue the sweep, idempotently.

        A pending or running tombstone returns as-is (the enqueue collapses onto the job it already
        has); a completed one is a no-op; a failed one re-enqueues the same key and collapses onto
        the dead job, which this service refuses with the actionable explanation instead of
        stranding the tombstone.

        Resolution is tombstone-first: once the sweep has run, the document row is gone, so the
        request can no longer depend on it. The tombstone carries `requested_by_user_id`, which is
        the same ownership link the document row carried — the idempotent no-op contract survives
        the deletion, and a stranger's request stays a fixed, non-enumerable denial.
        """
        existing = self._deletions.get(actor.tenant_id, document_id)
        if existing is not None and existing.requested_by_user_id != actor.user_id:
            self._audit.record(
                action="request_deletion",
                outcome="denied",
                reason="deletion tombstone was requested by another user",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        if (
            existing is not None
            and existing.status is not DeletionStatus.FAILED
            and (
                existing.status is DeletionStatus.COMPLETED or self._documents.get(actor.tenant_id, document_id) is None
            )
        ):
            # PENDING and RUNNING collapse onto the job they already have; COMPLETED is a no-op.
            # A FAILED tombstone whose document row is already gone also returns as-is: reporting
            # the recorded failure honestly beats pretending another enqueue can help.
            self._audit.record(
                action="request_deletion",
                outcome="allowed",
                reason="deletion tombstone already exists",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            return RequestedDeletion(document_id=document_id, status=existing.status, job_id=existing.last_job_id)
        document = self._owned_document(actor, document_id, action="request_deletion", request_id=request_id)

        job = self._jobs.enqueue(
            job_type="delete_document",
            idempotency_key=f"delete:{document.id}",
            tenant_id=actor.tenant_id,
            correlation_id=request_id,
            request_id=request_id,
        )
        if not _is_deliverable(job):
            raise InvalidValue(
                f"a previous deletion attempt ended in {job.status.value}; the tombstone records why. "
                "Contact the operator to re-run the sweep."
            )

        now = self._clock.now()
        if existing is None:
            deletion = DocumentDeletion(
                document_id=document.id,
                tenant_id=actor.tenant_id,
                requested_by_user_id=actor.user_id,
                status=DeletionStatus.PENDING,
                report=None,
                last_error=None,
                last_job_id=job.id,
                created_at=now,
                updated_at=now,
            )
            self._deletions.add(deletion)
            status = DeletionStatus.PENDING
        else:
            # PENDING and RUNNING rows keep their state (the job collapse is the queue truth);
            # FAILED stays FAILED until the sweep actually re-enters `running`.
            status = existing.status
        self._audit.record(
            action="request_deletion",
            outcome="allowed",
            reason="deletion requested",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document.id,
        )
        return RequestedDeletion(document_id=document.id, status=status, job_id=job.id)

    def describe_deletion(self, *, actor: Actor, document_id: str, request_id: str | None = None) -> DocumentDeletion:
        """Return the owned document's tombstone, or raise the non-enumerable denial.

        Resolution is tombstone-first (see `request_deletion`): the documented poll contract — the
        tombstone stays readable after the document itself is gone — resolves ownership through the
        tombstone's `requested_by_user_id`, not through a document row the sweep has deleted.
        """
        existing = self._deletions.get(actor.tenant_id, document_id)
        if existing is not None:
            if existing.requested_by_user_id != actor.user_id:
                self._audit.record(
                    action="read_deletion",
                    outcome="denied",
                    reason="deletion tombstone was requested by another user",
                    actor_user_id=actor.user_id,
                    tenant_id=actor.tenant_id,
                    request_id=request_id,
                    resource_type="document",
                    resource_id=document_id,
                )
                raise AuthorizationDenied()
            return existing
        self._owned_document(actor, document_id, action="read_deletion", request_id=request_id)
        raise InvalidValue("deletion has not been requested for this document")

    # ------------------------------------------------------------------ running (worker side)

    def run_deletion(self, *, document_id: str, tenant_id: str, job_id: str) -> DeletionReport:
        """Execute one claimed deletion job end to end; every step is retry-safe."""
        existing = self._deletions.get(tenant_id, document_id)
        if existing is None:
            raise InvalidValue(f"deletion state for document {document_id} does not exist")
        if existing.status is DeletionStatus.COMPLETED:
            # A re-delivered job against a completed tombstone is an honest no-op: the sweep already
            # ran to the end, and its report — not the broker — is the authority.
            return existing.report or DeletionReport()
        if existing.status is not DeletionStatus.RUNNING:
            assert_transition(existing.status, DeletionStatus.RUNNING)
        processing = replace(
            existing,
            status=DeletionStatus.RUNNING,
            last_job_id=job_id,
            updated_at=self._clock.now(),
        )
        self._deletions.save(processing)

        try:
            versions_deleted, tokens_deleted = self._canonical.purge_document(document_id)
            self._processing.delete(tenant_id, document_id)

            removed = self._object_references.delete_for_document(tenant_id, document_id)
            objects_deleted = 0
            objects_deferred = 0
            checked_keys: set[tuple[str, str]] = set()
            for reference in removed:
                key_pair = (reference.bucket, reference.key)
                if key_pair in checked_keys:
                    continue
                checked_keys.add(key_pair)
                if self._object_references.exists_for_key(tenant_id, reference.bucket, reference.key):
                    objects_deferred += 1
                else:
                    self._storage.delete_object(bucket=reference.bucket, key=reference.key)
                    objects_deleted += 1

            uploads_deleted = self._uploads.delete_for_document(tenant_id, document_id)
            # Reading rows (sessions, events, positions) reference the document; they go before the
            # document row or the FK refuses the delete (caught by the F3-06 E2E journey).
            reading_rows_deleted = self._reading.delete_for_document(tenant_id, document_id)
            # Assessment rows (questions, attempts) reference the document; same FK rule as reading.
            assessment_rows_deleted = (
                self._assessments.delete_for_document(tenant_id, document_id) if self._assessments is not None else 0
            )
            self._documents.delete(tenant_id, document_id)

            report = DeletionReport(
                canonical_versions_deleted=versions_deleted,
                tokens_deleted=tokens_deleted,
                references_deleted=len(removed),
                uploads_deleted=uploads_deleted,
                reading_rows_deleted=reading_rows_deleted,
                assessment_rows_deleted=assessment_rows_deleted,
                objects_deleted=objects_deleted,
                objects_deferred=objects_deferred,
                backups_pending=True,
            )
            self._deletions.save(
                replace(
                    processing,
                    status=DeletionStatus.COMPLETED,
                    report=report,
                    last_error=None,
                    updated_at=self._clock.now(),
                )
            )
            self._audit.record(
                action="run_deletion",
                outcome="allowed",
                reason=(
                    f"deleted {versions_deleted} versions, {len(removed)} references, "
                    f"{objects_deleted} objects ({objects_deferred} deferred as shared)"
                ),
                actor_user_id=None,
                tenant_id=tenant_id,
                request_id=None,
                resource_type="document",
                resource_id=document_id,
            )
            return report
        except Exception as error:
            self._deletions.save(
                replace(
                    processing,
                    status=DeletionStatus.FAILED,
                    last_error=str(error)[:_MAX_ERROR_LENGTH],
                    updated_at=self._clock.now(),
                )
            )
            raise

    # ------------------------------------------------------------------ internal

    def delete_activity(self, *, actor: Actor, request_id: str | None = None) -> ActivityDeletionReport:
        """Wipe the requesting user's activity across their owned documents (F5-06, ADR 0033 D6).

        Insights rebuild empty by construction (ADR 0031 D1) — there is nothing else to clean. The
        calibration loss is the visible, intended consequence: speed targets fall back to guidance
        (ADR 0030 D5) until a new calibration exists.
        """
        documents = self._documents.list_for_owner(actor.tenant_id, actor.user_id)
        reading_rows = 0
        attempts = 0
        for document in documents:
            reading_rows += self._reading.delete_for_document(actor.tenant_id, document.id)
            if self._assessments is not None:
                attempts += self._assessments.delete_for_document(actor.tenant_id, document.id)
        calibration_rows = (
            self._calibrations.delete_for_user(actor.tenant_id, actor.user_id) if self._calibrations is not None else 0
        )
        self._audit.record(
            action="delete_activity",
            outcome="succeeded",
            reason="user requested their activity wipe",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="user_activity",
            resource_id=actor.user_id,
        )
        return ActivityDeletionReport(
            documents=len(documents),
            reading_rows_deleted=reading_rows,
            attempts_deleted=attempts,
            calibration_rows_deleted=calibration_rows,
        )

    def _owned_document(self, actor: Actor, document_id: str, *, request_id: str | None, action: str) -> Document:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        return document


def _is_deliverable(job: Job) -> bool:
    """Whether an enqueued job can still be delivered (mirrors the ingestion service's guard)."""
    return is_retry_eligible(job) or job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
