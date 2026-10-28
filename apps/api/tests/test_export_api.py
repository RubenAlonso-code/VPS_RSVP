"""The export and activity-deletion API (F5-06, ADR 0033): the contract end to end.

The worker's generation is exercised through the service's own entry (the Celery branch is a thin
dispatch); the pins are the contract ones: queued request, ready bundle with integrity fields,
streamed download, 409 before ready, 410 after expiry with a lazy purge, owner scoping, and the
activity wipe whose counts match what was seeded.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.memory.assessment import InMemoryAssessmentRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.adapters.memory.exports import InMemoryExportRepository
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentDeletionRepository,
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
    InMemoryUploadRepository,
)
from app.application.deletion import DeletionService
from app.application.exports import ExportService
from app.application.jobs import JobService
from app.domain.assessment import (
    ASSESSMENT_SCORING_VERSION,
    AssessmentAttempt,
    AttemptAnswer,
    QuestionQuality,
)
from app.domain.calibration import CalibrationProfile, CalibrationRun, CalibrationTrial, ProfileStatus, RunStatus
from app.domain.export import ACTIVITY_EXPORT_SCHEMA_VERSION
from app.domain.reading import ReadingEvent, ReadingEventType, ReadingMode, ReadingSession
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness

DOC = "550e8400-e29b-41d4-a716-446655440000"
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


class _UuidIds:
    """The IdGenerator port with real uuid4 identifiers."""

    def new_id(self) -> str:
        return str(uuid.uuid4())


class _MutableClock:
    """A clock the test can advance: expiry is a consequence of time, not of stored state.

    It satisfies both clock contracts in play: the Clock protocol's `.now()` (JobService, the
    deletion service) and ExportService's plain callable. The mutable attribute is `current` —
    naming it `now` would shadow the method the Clock protocol calls.
    """

    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def now(self) -> datetime:
        return self.current


class _StubCanonical:
    """The activity wipe never touches canonical content; the stub satisfies the constructor."""

    def save_version(self, *args: object, **kwargs: object) -> object: ...

    def get_version(self, document_id: str, version: int) -> None:
        return None

    def get_version_by_id(self, document_id: str, version_id: str) -> None:
        return None


@dataclass
class ExportApiHarness:
    """The app with injected export and deletion services over in-memory stores."""

    http: TestClient
    documents: InMemoryDocumentRepository
    reading: InMemoryReadingRepository
    assessments: InMemoryAssessmentRepository
    calibrations: InMemoryCalibrationRepository
    exports: InMemoryExportRepository
    storage: InMemoryObjectStorage
    clock: _MutableClock
    export_service: ExportService
    headers: dict[str, str]
    stranger_headers: dict[str, str]
    tenant_id: str
    user_id: str


def build_api() -> ExportApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    reading = InMemoryReadingRepository()
    assessments = InMemoryAssessmentRepository()
    calibrations = InMemoryCalibrationRepository()
    exports = InMemoryExportRepository()
    storage = InMemoryObjectStorage()
    clock = _MutableClock(NOW)
    audit = RecordingAuditLog()
    jobs = JobService(
        jobs=InMemoryJobRepository(),
        publisher=InMemoryJobPublisher(),
        identifiers=_UuidIds(),
        clock=clock,
        audit=audit,
    )
    export_service = ExportService(
        documents=documents,
        reading=reading,
        assessments=assessments,
        exports=exports,
        storage=storage,
        jobs=jobs,
        audit=audit,
        bucket="test-bucket",
        calibrations=calibrations,
        clock=clock,
    )
    deletion_service = DeletionService(
        documents=documents,
        uploads=InMemoryUploadRepository(),
        object_references=InMemoryObjectReferenceRepository(),
        processing=InMemoryDocumentProcessingRepository(),
        canonical=_StubCanonical(),
        reading=reading,
        assessments=assessments,
        calibrations=calibrations,
        deletions=InMemoryDocumentDeletionRepository(),
        storage=storage,
        jobs=jobs,
        identifiers=_UuidIds(),
        clock=clock,
        audit=audit,
        bucket="test-bucket",
    )
    app = create_app(
        identity_service=identity.service,
        export_service=export_service,
        deletion_service=deletion_service,
    )
    http = TestClient(app)
    registered = http.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.invalid",
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert registered.status_code == 201, registered.text
    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    me = http.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session.token}"}).json()
    documents.add(
        Document(
            id=DOC,
            tenant_id=me["tenant_id"],
            owner_user_id=me["user_id"],
            title="First",
            created_at=NOW,
        )
    )
    return ExportApiHarness(
        http=http,
        documents=documents,
        reading=reading,
        assessments=assessments,
        calibrations=calibrations,
        exports=exports,
        storage=storage,
        clock=clock,
        export_service=export_service,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
        tenant_id=me["tenant_id"],
        user_id=me["user_id"],
    )


@pytest.fixture()
def api() -> ExportApiHarness:
    return build_api()


def _seed_activity(api: ExportApiHarness) -> None:
    api.reading.register_session(
        ReadingSession(
            document_id=DOC,
            tenant_id=api.tenant_id,
            session_id="s1",
            device_id="device-1",
            mode=ReadingMode.RSVP,
            created_at=NOW,
        )
    )
    accepted, _, _ = api.reading.ingest_events(
        [
            ReadingEvent(
                document_id=DOC,
                tenant_id=api.tenant_id,
                session_id="s1",
                device_id="device-1",
                event_id="event-1",
                seq=1,
                type=ReadingEventType.POSITION_REPORT,
                occurred_at=NOW + timedelta(seconds=1),
                payload={"token": 100},
            )
        ],
        recorded_at=NOW,
    )
    assert accepted == ("event-1",)
    api.assessments.save_attempt(
        AssessmentAttempt(
            attempt_id="attempt-1",
            tenant_id=api.tenant_id,
            document_id=DOC,
            user_id=api.user_id,
            question_id="question-1",
            answer=AttemptAnswer(label="a"),
            correct=True,
            scoring_version=ASSESSMENT_SCORING_VERSION,
            question_quality=QuestionQuality.REVIEWED,
            created_at=NOW,
        )
    )
    api.calibrations.save_run(
        CalibrationRun(
            run_id="run-1",
            tenant_id=api.tenant_id,
            user_id=api.user_id,
            language="en",
            domain="general",
            seed="seed-1",
            trial_wpm=(250, 400),
            status=RunStatus.COMPLETED,
            created_at=NOW,
        )
    )
    api.calibrations.add_trial(
        CalibrationTrial(
            run_id="run-1",
            trial_index=0,
            target_wpm=250,
            effective_wpm=270,
            comprehension=85,
            confidence=80,
            effort=2,
            fatigue=1,
            recorded_at=NOW,
        )
    )
    api.calibrations.save_profile(
        CalibrationProfile(
            tenant_id=api.tenant_id,
            user_id=api.user_id,
            language="en",
            domain="general",
            status=ProfileStatus.ACTIVE,
            recommended_low=250,
            recommended_high=600,
            trials_count=2,
            usable_count=2,
        )
    )


def _request_export(api: ExportApiHarness) -> dict:
    response = api.http.post("/api/v1/exports", headers=api.headers)
    assert response.status_code == 202, response.text
    return response.json()


def _generate(api: ExportApiHarness, export_id: str) -> dict:
    """The worker's entry, called directly: the Celery branch is a thin dispatch around it."""
    return api.export_service.run_export(export_id=export_id).model_dump()


class TestRequestAndStatus:
    def test_request_is_queued_and_listed(self, api: ExportApiHarness) -> None:
        body = _request_export(api)
        assert body["status"] == "pending"
        assert body["schema_version"] == ACTIVITY_EXPORT_SCHEMA_VERSION
        listed = api.http.get("/api/v1/exports", headers=api.headers)
        assert [row["export_id"] for row in listed.json()] == [body["export_id"]]

    def test_generation_finalizes_the_row(self, api: ExportApiHarness) -> None:
        _seed_activity(api)
        body = _request_export(api)
        ready = _generate(api, body["export_id"])
        assert ready["status"] == "ready"
        assert ready["sha256_hex"] and ready["size_bytes"] and ready["expires_at"]
        status_ = api.http.get(f"/api/v1/exports/{body['export_id']}", headers=api.headers)
        assert status_.json()["status"] == "ready"

    def test_bundle_carries_the_seeded_activity(self, api: ExportApiHarness) -> None:
        _seed_activity(api)
        body = _request_export(api)
        _generate(api, body["export_id"])
        download = api.http.get(f"/api/v1/exports/{body['export_id']}/download", headers=api.headers)
        assert download.status_code == 200
        bundle = json.loads(download.content)
        assert bundle["schema_version"] == ACTIVITY_EXPORT_SCHEMA_VERSION
        section = bundle["documents"][0]
        assert section["sessions"][0]["session_id"] == "s1"
        assert section["events"][0]["payload"] == {"token": 100}
        assert section["attempts"][0]["attempt_id"] == "attempt-1"
        assert bundle["calibration"]["runs"][0]["run_id"] == "run-1"
        assert bundle["calibration"]["profiles"][0]["recommended_low"] == 250

    def test_download_before_ready_is_409(self, api: ExportApiHarness) -> None:
        body = _request_export(api)
        download = api.http.get(f"/api/v1/exports/{body['export_id']}/download", headers=api.headers)
        assert download.status_code == 409

    def test_second_pending_export_is_refused(self, api: ExportApiHarness) -> None:
        """R1-unbounded-export-jobs: one in-flight export per user (cleanup P1 item 1)."""
        first = _request_export(api)
        second = api.http.post("/api/v1/exports", headers=api.headers)
        assert second.status_code == 409
        assert second.json()["error"]["message"] == "the user already has an export in flight"
        listed = api.http.get("/api/v1/exports", headers=api.headers)
        assert [row["export_id"] for row in listed.json()] == [first["export_id"]]

    def test_request_is_accepted_again_once_the_first_is_terminal(self, api: ExportApiHarness) -> None:
        """The guard bounds in-flight work, not lifetime volume: a ready row admits a new one."""
        first = _request_export(api)
        _generate(api, first["export_id"])
        second = _request_export(api)
        assert second["export_id"] != first["export_id"]
        assert second["status"] == "pending"

    def test_failed_export_re_runs_on_redelivery(self, api: ExportApiHarness) -> None:
        """R3-failed-export-retry-noop: a retry redelivery re-runs a failed row (P1 item 2)."""
        from pytest import MonkeyPatch

        body = _request_export(api)
        service = api.export_service

        def _failing_generate(export: object) -> object:
            raise RuntimeError("storage unavailable")

        with MonkeyPatch.context() as patch:
            patch.setattr(service, "_generate", _failing_generate)
            with pytest.raises(RuntimeError, match="storage unavailable"):
                service.run_export(export_id=body["export_id"])
        row = api.http.get(f"/api/v1/exports/{body['export_id']}", headers=api.headers).json()
        assert row["status"] == "failed"
        assert "storage unavailable" in row["last_error"]

        # The job's retry redelivery re-runs the failed export instead of "succeeding" on it.
        ready = service.run_export(export_id=body["export_id"])
        assert ready.status.value == "ready"
        assert ready.sha256_hex is not None


class TestExpiry:
    def test_expired_download_answers_410_and_purges(self, api: ExportApiHarness) -> None:
        body = _request_export(api)
        _generate(api, body["export_id"])
        api.clock.current = NOW + timedelta(hours=25)
        download = api.http.get(f"/api/v1/exports/{body['export_id']}/download", headers=api.headers)
        assert download.status_code == 410
        row = api.http.get(f"/api/v1/exports/{body['export_id']}", headers=api.headers)
        assert row.json()["status"] == "purged"

    def test_a_new_request_purges_expired_packages_first(self, api: ExportApiHarness) -> None:
        first = _request_export(api)
        _generate(api, first["export_id"])
        api.clock.current = NOW + timedelta(hours=25)
        second = _request_export(api)
        old = api.http.get(f"/api/v1/exports/{first['export_id']}", headers=api.headers)
        assert old.json()["status"] == "purged"
        assert second["status"] == "pending"


class TestOwnership:
    def test_stranger_sees_nothing_and_downloads_nothing(self, api: ExportApiHarness) -> None:
        _seed_activity(api)
        body = _request_export(api)
        _generate(api, body["export_id"])
        listed = api.http.get("/api/v1/exports", headers=api.stranger_headers)
        assert listed.json() == []
        download = api.http.get(f"/api/v1/exports/{body['export_id']}/download", headers=api.stranger_headers)
        assert download.status_code == 403
        assert download.json()["error"]["message"] == "forbidden"
        status_ = api.http.get(f"/api/v1/exports/{body['export_id']}", headers=api.stranger_headers)
        assert status_.status_code == 403


class TestActivityWipe:
    def test_wipe_removes_everything_and_the_bundle_rebuilds_empty(self, api: ExportApiHarness) -> None:
        _seed_activity(api)
        wiped = api.http.delete("/api/v1/me/activity", headers=api.headers)
        assert wiped.status_code == 200
        report = wiped.json()
        assert report["documents"] == 1
        assert report["reading_rows_deleted"] == 2  # one session + one event
        assert report["attempts_deleted"] == 1
        assert report["calibration_rows_deleted"] == 3  # run + trial + profile
        # The evidence the guardrail read is gone (ADR 0030 D5 consequence, ADR 0033 D6).
        assert (
            api.calibrations.get_profile(tenant_id=api.tenant_id, user_id=api.user_id, language="en", domain="general")
            is None
        )
        # A fresh export of the wiped state is honestly empty (deletion consistency, F5-06).
        body = _request_export(api)
        _generate(api, body["export_id"])
        download = api.http.get(f"/api/v1/exports/{body['export_id']}/download", headers=api.headers)
        bundle = json.loads(download.content)
        assert bundle["documents"][0]["sessions"] == []
        assert bundle["calibration"] == {"runs": [], "trials": [], "profiles": []}
