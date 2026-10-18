"""The export application service (F5-06, ADR 0033): protected, expiring, owner-scoped bundles.

The service owns authorization, the idempotent enqueue, and the expiry lifecycle; the bundle
itself is the domain's pure derivation. Expiry is enforced twice: a download after it answers 410
and purges lazily, and every new request purges the user's expired packages first. Objects live
under a private key prefix and downloads stream through the API — never a presigned URL.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

from app.application.jobs import JobService
from app.application.ports import (
    AssessmentRepository,
    AuditLog,
    CalibrationRepository,
    DocumentRepository,
    ExportRepository,
    ObjectStorage,
    ReadingRepository,
)
from app.domain.assessment import AssessmentAttempt
from app.domain.authorization import Actor
from app.domain.calibration import CalibrationProfile, CalibrationRun, CalibrationTrial
from app.domain.errors import AuthorizationDenied
from app.domain.export import (
    EXPORT_TTL_HOURS,
    ActivityExport,
    ExportAlreadyInFlight,
    ExportExpired,
    ExportStatus,
    InvalidExportState,
    build_activity_bundle,
)
from app.domain.jobs import JobType
from app.domain.reading import ReadingEvent, ReadingPosition, ReadingSession
from app.domain.uploads import CommittedPart

_DOWNLOAD_CHUNK_BYTES = 64 * 1024


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ExportService:
    """Reads the user's own stores, bundles them once, and guards the package until it expires."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        reading: ReadingRepository,
        assessments: AssessmentRepository,
        exports: ExportRepository,
        storage: ObjectStorage,
        jobs: JobService,
        audit: AuditLog,
        bucket: str,
        calibrations: CalibrationRepository | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._documents = documents
        self._reading = reading
        self._assessments = assessments
        self._exports = exports
        self._storage = storage
        self._jobs = jobs
        self._audit = audit
        self._bucket = bucket
        # Optional: the calibration evidence joins the bundle only when a store is wired.
        self._calibrations = calibrations
        self._clock = clock or _utc_now

    def request_export(self, *, actor: Actor, request_id: str | None = None) -> ActivityExport:
        """Queue one export of the requesting user's own activity (F5-06 S1).

        The request first purges the user's expired packages, then enqueues with the export id as
        the idempotency key: one row, one job, exactly one bundle per accepted request. A user with
        an export still pending is refused: each accepted request enqueues a full generation job,
        so without this guard a client could enqueue them without bound (cleanup P1 item 1).
        """
        self._purge_expired_for_user(actor.tenant_id, actor.user_id)
        if any(row.status is ExportStatus.PENDING for row in self._exports.for_user(actor.tenant_id, actor.user_id)):
            raise ExportAlreadyInFlight("the user already has an export in flight")
        export = ActivityExport(
            export_id=str(uuid.uuid4()),
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            requested_at=self._clock(),
        )
        self._exports.save(export)
        self._jobs.enqueue(
            job_type=JobType.EXPORT_ACTIVITY,
            idempotency_key=f"export_activity:{export.export_id}",
            tenant_id=actor.tenant_id,
            correlation_id=request_id,
        )
        self._audit.record(
            action="export_requested",
            outcome="accepted",
            reason="user requested an activity export",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="export",
            resource_id=export.export_id,
        )
        return export

    def run_export(self, *, export_id: str, request_id: str | None = None) -> ActivityExport:
        """The worker entry (F5-06 S2): build the bundle, store it privately, finalize the row.

        A redelivery of a terminal export (ready, purged) is a no-op, like every dedup guard. A
        FAILED row re-runs: the job's retry policy must reach real attempts, not "succeed" by
        echoing the failure back (cleanup P1 item 2). A failure records the honest `failed` state
        before propagating to the job's failure policy.
        """
        export = self._exports.get(export_id)
        if export is None:
            raise InvalidExportState("export row is missing")
        if export.status in (ExportStatus.READY, ExportStatus.PURGED):
            return export
        try:
            ready = self._generate(export)
        except Exception as error:
            self._exports.save(
                export.model_copy(
                    update={"status": ExportStatus.FAILED, "last_error": f"{type(error).__name__}: {error}"[:500]}
                )
            )
            raise
        self._audit.record(
            action="export_ready",
            outcome="succeeded",
            reason="the worker finalized the activity export",
            actor_user_id=export.user_id,
            tenant_id=export.tenant_id,
            request_id=request_id,
            resource_type="export",
            resource_id=export.export_id,
        )
        return ready

    def _generate(self, export: ActivityExport) -> ActivityExport:
        documents = self._documents.list_for_owner(export.tenant_id, export.user_id)
        sessions: list[ReadingSession] = []
        events: list[ReadingEvent] = []
        positions: list[ReadingPosition] = []
        attempts: list[AssessmentAttempt] = []
        for document in documents:
            sessions.extend(self._reading.sessions_for_document(document.id))
            events.extend(self._reading.events_for_document(document.id))
            positions.extend(self._reading.positions_for_document(document.id))
            attempts.extend(self._assessments.attempts_for_document(document.id, export.user_id))
        runs: list[CalibrationRun] = []
        trials: list[CalibrationTrial] = []
        profiles: list[CalibrationProfile] = []
        if self._calibrations is not None:
            runs = self._calibrations.runs_for_user(export.tenant_id, export.user_id)
            trials = [trial for run in runs for trial in self._calibrations.trials_of_run(run.run_id)]
            profiles = self._calibrations.profiles_for_user(export.tenant_id, export.user_id)
        generated_at = self._clock()
        bundle = build_activity_bundle(
            documents=documents,
            sessions=sessions,
            events=events,
            positions=positions,
            attempts=attempts,
            calibration_runs=runs,
            calibration_trials=trials,
            calibration_profiles=profiles,
            generated_at=generated_at,
        )
        payload = json.dumps(bundle, ensure_ascii=False, sort_keys=True).encode("utf-8")
        object_key = f"exports/{export.tenant_id}/{export.user_id}/{export.export_id}.json"
        self._store(object_key, payload)
        completed_at = self._clock()
        ready = export.model_copy(
            update={
                "status": ExportStatus.READY,
                "object_key": object_key,
                "sha256_hex": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "completed_at": completed_at,
                "expires_at": completed_at + timedelta(hours=EXPORT_TTL_HOURS),
            }
        )
        self._exports.save(ready)
        return ready

    def _store(self, object_key: str, payload: bytes) -> None:
        """Store the bundle through the same multipart path the server-proxied uploads use."""
        upload_id = self._storage.create_multipart_upload(
            bucket=self._bucket, key=object_key, content_type="application/json"
        )
        try:
            etag = self._storage.upload_part(
                bucket=self._bucket,
                key=object_key,
                part_number=1,
                storage_upload_id=upload_id,
                data=payload,
            )
            self._storage.complete_multipart_upload(
                bucket=self._bucket,
                key=object_key,
                storage_upload_id=upload_id,
                parts=[CommittedPart(part_number=1, etag=etag)],
            )
        except Exception:
            self._storage.abort_multipart_upload(bucket=self._bucket, key=object_key, storage_upload_id=upload_id)
            raise

    def export_status(self, *, actor: Actor, export_id: str, request_id: str | None = None) -> ActivityExport:
        """One of the user's own export rows (F5-06 S3)."""
        return self._owned_export(actor, export_id, request_id)

    def list_exports(self, *, actor: Actor) -> list[ActivityExport]:
        """The user's own exports, newest first — the bundle rule, applied to rows."""
        return self._exports.for_user(actor.tenant_id, actor.user_id)

    def download(
        self, *, actor: Actor, export_id: str, request_id: str | None = None
    ) -> tuple[ActivityExport, Iterator[bytes]]:
        """The owner's bundle stream; expired packages answer 410 and purge lazily (F5-06 S3)."""
        export = self._owned_export(actor, export_id, request_id)
        if export.is_expired(self._clock()):
            self._purge(export, request_id)
            raise ExportExpired("this export expired; request a fresh one")
        if export.status is not ExportStatus.READY or export.object_key is None:
            raise InvalidExportState("the export is not ready for download")
        self._audit.record(
            action="export_downloaded",
            outcome="succeeded",
            reason="the owner downloaded the activity export",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="export",
            resource_id=export.export_id,
        )
        return (
            export,
            self._storage.stream_object(bucket=self._bucket, key=export.object_key, chunk_size=_DOWNLOAD_CHUNK_BYTES),
        )

    def _owned_export(self, actor: Actor, export_id: str, request_id: str | None) -> ActivityExport:
        export = self._exports.get(export_id)
        if export is None or export.tenant_id != actor.tenant_id or export.user_id != actor.user_id:
            self._audit.record(
                action="export_accessed",
                outcome="denied",
                reason="export is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="export",
                resource_id=export_id,
            )
            raise AuthorizationDenied()
        return export

    def _purge_expired_for_user(self, tenant_id: str, user_id: str) -> int:
        """Remove the user's expired packages before a new request (F5-06 S1/D4)."""
        now = self._clock()
        purged = 0
        for export in self._exports.for_user(tenant_id, user_id):
            if export.status is ExportStatus.READY and export.is_expired(now):
                self._purge(export, None)
                purged += 1
        return purged

    def _purge(self, export: ActivityExport, request_id: str | None) -> None:
        if export.object_key is not None:
            self._storage.delete_object(bucket=self._bucket, key=export.object_key)
        self._exports.save(export.model_copy(update={"status": ExportStatus.PURGED}))
        self._audit.record(
            action="export_purged",
            outcome="succeeded",
            reason="the export expired and its object was removed",
            actor_user_id=export.user_id,
            tenant_id=export.tenant_id,
            request_id=request_id,
            resource_type="export",
            resource_id=export.export_id,
        )
