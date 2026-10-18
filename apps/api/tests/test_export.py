"""The activity export domain (F5-06, ADR 0033): versioned point-in-time bundles.

The bundle is a pure derivation over the user's own stores: it groups by document, keeps the
calibration evidence separate (user-level, not per-document), and is JSON-serializable as is.
Expiry is derived on read, like calibration staleness — never a second state to drift.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domain.assessment import (
    ASSESSMENT_SCORING_VERSION,
    AssessmentAttempt,
    AttemptAnswer,
    QuestionQuality,
)
from app.domain.calibration import CalibrationProfile, CalibrationRun, CalibrationTrial, ProfileStatus, RunStatus
from app.domain.export import (
    ACTIVITY_EXPORT_SCHEMA_VERSION,
    EXPORT_TTL_HOURS,
    ActivityExport,
    ExportStatus,
    build_activity_bundle,
)
from app.domain.reading import (
    ReadingEvent,
    ReadingEventType,
    ReadingMode,
    ReadingPosition,
    ReadingSession,
    TokenPosition,
)
from app.domain.uploads import Document

TENANT = "33333333-3333-3333-3333-333333333333"
USER = "44444444-4444-4444-4444-444444444444"
DOC_1 = "550e8400-e29b-41d4-a716-446655440000"
DOC_2 = "550e8400-e29b-41d4-a716-446655440001"
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


def document(document_id: str, title: str = "Doc") -> Document:
    return Document(id=document_id, tenant_id=TENANT, owner_user_id=USER, title=title, created_at=NOW)


def session(session_id: str, document_id: str) -> ReadingSession:
    return ReadingSession(
        document_id=document_id,
        tenant_id=TENANT,
        session_id=session_id,
        device_id="device-1",
        mode=ReadingMode.RSVP,
        created_at=NOW,
    )


def event(session_id: str, document_id: str, seq: int) -> ReadingEvent:
    return ReadingEvent(
        document_id=document_id,
        tenant_id=TENANT,
        session_id=session_id,
        device_id="device-1",
        event_id=f"event-{session_id}-{seq}",
        seq=seq,
        type=ReadingEventType.POSITION_REPORT,
        occurred_at=NOW + timedelta(seconds=seq),
        payload={"token": seq * 100},
    )


def attempt(attempt_id: str, document_id: str, *, correct: bool) -> AssessmentAttempt:
    return AssessmentAttempt(
        attempt_id=attempt_id,
        tenant_id=TENANT,
        document_id=document_id,
        user_id=USER,
        question_id=f"question-{attempt_id}",
        answer=AttemptAnswer(label="a"),
        correct=correct,
        scoring_version=ASSESSMENT_SCORING_VERSION,
        question_quality=QuestionQuality.REVIEWED,
        created_at=NOW,
    )


def position(document_id: str, device_id: str = "device-1") -> ReadingPosition:
    return ReadingPosition(
        document_id=document_id,
        tenant_id=TENANT,
        device_id=device_id,
        position=TokenPosition(version=1, node_stable_id="node-1", token_ordinal=42, mode=ReadingMode.RSVP),
        updated_at=NOW,
    )


def run(run_id: str = "run-1") -> CalibrationRun:
    return CalibrationRun(
        run_id=run_id,
        tenant_id=TENANT,
        user_id=USER,
        language="en",
        domain="general",
        seed="seed-1",
        trial_wpm=(250, 400),
        status=RunStatus.COMPLETED,
        created_at=NOW,
    )


def trial(run_id: str = "run-1", index: int = 0) -> CalibrationTrial:
    return CalibrationTrial(
        run_id=run_id,
        trial_index=index,
        target_wpm=250,
        effective_wpm=270,
        comprehension=85,
        confidence=80,
        effort=2,
        fatigue=1,
        recorded_at=NOW,
    )


def profile() -> CalibrationProfile:
    return CalibrationProfile(
        tenant_id=TENANT,
        user_id=USER,
        language="en",
        domain="general",
        status=ProfileStatus.ACTIVE,
        recommended_low=250,
        recommended_high=600,
        trials_count=4,
        usable_count=2,
    )


class TestActivityBundle:
    def test_bundle_is_versioned_and_serializable(self) -> None:
        bundle = build_activity_bundle(
            documents=[document(DOC_1)],
            sessions=[session("s1", DOC_1)],
            events=[event("s1", DOC_1, 1)],
            positions=[position(DOC_1)],
            attempts=[attempt("a1", DOC_1, correct=True)],
            calibration_runs=[run()],
            calibration_trials=[trial()],
            calibration_profiles=[profile()],
            generated_at=NOW,
        )
        assert bundle["schema_version"] == ACTIVITY_EXPORT_SCHEMA_VERSION == "activity-export-v1"
        assert bundle["generated_at"] == NOW.isoformat()
        json.dumps(bundle)  # the bundle is the artifact; it must serialize as is

    def test_bundle_groups_by_document_and_keeps_calibration_separate(self) -> None:
        bundle: dict[str, Any] = build_activity_bundle(
            documents=[document(DOC_1), document(DOC_2, "Second")],
            sessions=[session("s1", DOC_1), session("s2", DOC_2)],
            events=[event("s1", DOC_1, 1), event("s2", DOC_2, 1)],
            positions=[position(DOC_1), position(DOC_2, "device-2")],
            attempts=[attempt("a1", DOC_1, correct=True), attempt("a2", DOC_2, correct=False)],
            calibration_runs=[run()],
            calibration_trials=[trial(), trial(index=1)],
            calibration_profiles=[profile()],
            generated_at=NOW,
        )
        sections = {entry["document_id"]: entry for entry in bundle["documents"]}
        assert set(sections) == {DOC_1, DOC_2}
        assert sections[DOC_1]["sessions"][0]["session_id"] == "s1"
        assert sections[DOC_2]["attempts"][0]["attempt_id"] == "a2"
        assert sections[DOC_1]["events"][0]["payload"] == {"token": 100}
        calibration = bundle["calibration"]
        assert calibration["runs"][0]["run_id"] == "run-1"
        assert len(calibration["trials"]) == 2
        assert calibration["profiles"][0]["recommended_low"] == 250

    def test_documents_without_activity_still_appear(self) -> None:
        bundle = build_activity_bundle(
            documents=[document(DOC_1)],
            sessions=[],
            events=[],
            positions=[],
            attempts=[],
            calibration_runs=[],
            calibration_trials=[],
            calibration_profiles=[],
            generated_at=NOW,
        )
        assert bundle["documents"][0]["document_id"] == DOC_1
        assert bundle["documents"][0]["sessions"] == []
        assert bundle["calibration"] == {"runs": [], "trials": [], "profiles": []}


class TestExportRowsAndExpiry:
    def test_ttl_is_short(self) -> None:
        assert EXPORT_TTL_HOURS == 24

    def test_status_vocabulary(self) -> None:
        assert {status.value for status in ExportStatus} == {"pending", "ready", "failed", "purged"}

    def test_expiry_is_derived_on_read(self) -> None:
        row = ActivityExport(
            export_id="export-1",
            tenant_id=TENANT,
            user_id=USER,
            status=ExportStatus.READY,
            object_key="exports/t/u/export-1.json",
            requested_at=NOW,
            completed_at=NOW,
            expires_at=NOW + timedelta(hours=EXPORT_TTL_HOURS),
        )
        assert row.is_expired(NOW + timedelta(hours=23)) is False
        assert row.is_expired(NOW + timedelta(hours=EXPORT_TTL_HOURS)) is True

    def test_pending_rows_never_expire(self) -> None:
        row = ActivityExport(export_id="export-2", tenant_id=TENANT, user_id=USER, requested_at=NOW)
        assert row.status is ExportStatus.PENDING
        assert row.is_expired(NOW + timedelta(days=365)) is False
