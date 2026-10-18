"""The insights domain (F5-04, ADR 0031): versioned raw measures derived on read.

The derivation is pure: sessions, events, and attempts go in; a versioned snapshot comes out.
These tests pin the honesty rules — missing data is never a zero, counts never borrow time math
across sessions or devices, appealed attempts never count as comprehension evidence.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.domain.assessment import (
    ASSESSMENT_SCORING_VERSION,
    AssessmentAttempt,
    AttemptAnswer,
    AttemptStatus,
    QuestionQuality,
)
from app.domain.insights import (
    AGGREGATE_COMPUTATION_VERSION,
    METRIC_DICTIONARY,
    MIN_METRIC_SAMPLES,
    derive_document_insights,
)
from app.domain.reading import ReadingEvent, ReadingEventType, ReadingMode, ReadingSession

DOCUMENT = "22222222-2222-2222-2222-222222222222"
TENANT = "33333333-3333-3333-3333-333333333333"
USER = "44444444-4444-4444-4444-444444444444"
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


def session(session_id: str, mode: str = "rsvp", device: str = "device-1") -> ReadingSession:
    return ReadingSession(
        document_id=DOCUMENT,
        tenant_id=TENANT,
        session_id=session_id,
        device_id=device,
        mode=ReadingMode(mode),
        created_at=NOW,
    )


def event(
    session_id: str,
    seq: int,
    type_: str,
    at: datetime,
    *,
    device: str = "device-1",
    payload: dict | None = None,
    late: bool = False,
) -> ReadingEvent:
    return ReadingEvent(
        document_id=DOCUMENT,
        tenant_id=TENANT,
        session_id=session_id,
        device_id=device,
        event_id=f"event-{session_id}-{seq}",
        seq=seq,
        type=ReadingEventType(type_),
        occurred_at=at,
        payload=payload or {},
        is_late=late,
    )


def attempt(attempt_id: str, *, correct: bool, status: str = "scored", quality: str = "reviewed") -> AssessmentAttempt:
    return AssessmentAttempt(
        attempt_id=attempt_id,
        tenant_id=TENANT,
        document_id=DOCUMENT,
        user_id=USER,
        question_id=f"question-{attempt_id}",
        answer=AttemptAnswer(label="a"),
        correct=correct,
        scoring_version=ASSESSMENT_SCORING_VERSION,
        question_quality=QuestionQuality(quality),
        status=AttemptStatus(status),
        created_at=NOW,
    )


def position(session_id: str, seq: int, at: datetime, token: int, device: str = "device-1") -> ReadingEvent:
    return event(session_id, seq, "position_report", at, device=device, payload={"token": token})


def metric(insights, name: str):
    return insights.metrics[name]


class TestDictionaryAndVersion:
    def test_version_is_pinned(self) -> None:
        assert AGGREGATE_COMPUTATION_VERSION == "insights-aggregates-v1"

    def test_dictionary_covers_every_metric_with_caveats(self) -> None:
        names = {spec.name for spec in METRIC_DICTIONARY}
        assert {
            "session_count",
            "event_count",
            "pause_count",
            "rewind_count",
            "tokens_per_minute",
            "comprehension_ratio",
            "rewind_ratio",
            "pause_rate_per_10min",
            "active_minutes",
            "late_event_ratio",
        } <= names
        by_name = {spec.name: spec for spec in METRIC_DICTIONARY}
        assert "token" in by_name["tokens_per_minute"].caveat.lower()  # tokens, not words
        assert all(spec.unit and spec.source for spec in METRIC_DICTIONARY)


class TestRawMeasures:
    def test_speed_comes_from_forward_deltas_within_one_session(self) -> None:
        sessions = [session("s1")]
        events = [
            position("s1", 1, NOW, 100),
            position("s1", 2, NOW + timedelta(seconds=60), 400),  # +300 in 60s
            position("s1", 3, NOW + timedelta(seconds=120), 700),  # +300 in 60s
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=sessions,
            events=events,
            attempts=[],
            language="en",
            difficulty=None,
        )
        speed = metric(insights, "tokens_per_minute")
        assert speed.value == 300.0
        assert speed.sample_count == 2
        assert insights.rewind_count == 0

    def test_rewinds_are_counted_and_excluded_from_speed(self) -> None:
        events = [
            position("s1", 1, NOW, 100),
            position("s1", 2, NOW + timedelta(seconds=60), 400),  # forward
            position("s1", 3, NOW + timedelta(seconds=120), 150),  # rewind
            position("s1", 4, NOW + timedelta(seconds=180), 450),  # forward
            position("s1", 5, NOW + timedelta(seconds=240), 600),  # forward
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        assert insights.rewind_count == 1
        assert metric(insights, "rewind_ratio").value == 0.25  # 1 rewind of 4 nonzero pairs
        speed = metric(insights, "tokens_per_minute")
        assert speed.sample_count == 3  # rewinds never become speed samples

    def test_missing_token_payloads_are_missing_data_never_zeros(self) -> None:
        events = [
            event("s1", 1, "position_report", NOW, payload={"note": "opaque"}),
            event("s1", 2, "playback_ended", NOW + timedelta(minutes=5)),
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        speed = metric(insights, "tokens_per_minute")
        assert speed.value is None and speed.sample_count == 0
        assert speed.insufficient_sample is True
        assert "tokens_per_minute" in insights.missing
        assert metric(insights, "rewind_ratio").value is None

    def test_active_minutes_and_pause_rate(self) -> None:
        events = [
            event("s1", 1, "playback_started", NOW),
            event("s1", 2, "playback_paused", NOW + timedelta(minutes=12)),  # span 1: 12 min
            event("s1", 3, "playback_started", NOW + timedelta(minutes=14)),
            event("s1", 4, "playback_ended", NOW + timedelta(minutes=24)),  # span 2: 10 min
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        active = metric(insights, "active_minutes")
        assert active.value == 22.0
        assert insights.pause_count == 1
        rate = metric(insights, "pause_rate_per_10min")
        assert rate.value is not None and abs(rate.value - 1 / 2.2) < 1e-9
        # A dangling start (no pause/end) contributes no span at all.
        dangling = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s2")],
            events=[event("s2", 1, "playback_started", NOW)],
            attempts=[],
            language=None,
            difficulty=None,
        )
        assert metric(dangling, "active_minutes").value is None

    def test_comprehension_excludes_appealed_attempts(self) -> None:
        attempts = [
            attempt("a1", correct=True),
            attempt("a2", correct=False),
            attempt("a3", correct=True, status="appealed"),
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=[],
            attempts=attempts,
            language=None,
            difficulty=None,
        )
        ratio = metric(insights, "comprehension_ratio")
        assert ratio.value == 0.5
        assert ratio.sample_count == 2  # the appeal is excluded, not scored as wrong

    def test_late_event_ratio_is_visible(self) -> None:
        events = [
            position("s1", 1, NOW, 100),
            position("s1", 2, NOW + timedelta(seconds=60), 400),
            event("s1", 3, "playback_ended", NOW + timedelta(minutes=5), late=True),
            event("s1", 4, "seek", NOW + timedelta(minutes=6), late=True),
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        ratio = metric(insights, "late_event_ratio")
        assert ratio.value == 0.5 and ratio.sample_count == 4


class TestSampleHonesty:
    def test_below_threshold_is_flagged(self) -> None:
        events = [
            position("s1", 1, NOW, 100),
            position("s1", 2, NOW + timedelta(seconds=60), 400),
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        speed = metric(insights, "tokens_per_minute")
        assert speed.sample_count < MIN_METRIC_SAMPLES
        assert speed.insufficient_sample is True
        assert speed.value == 300.0  # flagged, not hidden

    def test_five_samples_clear_the_flag(self) -> None:
        # Six events produce five consecutive pairs — the sample unit is the delta, not the event.
        events = [position("s1", seq, NOW + timedelta(seconds=60 * seq), 100 * seq) for seq in range(1, 7)]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=events,
            attempts=[],
            language=None,
            difficulty=None,
        )
        assert metric(insights, "tokens_per_minute").insufficient_sample is False

    def test_counts_are_exact_not_sampled(self) -> None:
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[session("s1")],
            events=[],
            attempts=[],
            language=None,
            difficulty=None,
        )
        assert insights.session_count == 1 and insights.event_count == 0


class TestDimensions:
    def test_modes_and_devices_break_down_without_time_math_across_them(self) -> None:
        sessions = [session("s1", mode="rsvp"), session("s2", mode="traditional", device="device-2")]
        events = [
            position("s1", 1, NOW, 100),
            position("s1", 2, NOW + timedelta(seconds=60), 400),  # rsvp: 300 tok/min
            position("s2", 1, NOW, 100, device="device-2"),
            position("s2", 2, NOW + timedelta(seconds=60), 250, device="device-2"),  # trad: 150
            event("s2", 3, "playback_ended", NOW + timedelta(minutes=2), device="device-2"),
        ]
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=sessions,
            events=events,
            attempts=[],
            language="en",
            difficulty=None,
        )
        by_mode = {entry.mode: entry for entry in insights.by_mode}
        assert by_mode["rsvp"].tokens_per_minute.value == 300.0
        assert by_mode["traditional"].tokens_per_minute.value == 150.0
        by_device = {entry.device_id: entry for entry in insights.by_device}
        assert by_device["device-1"].session_count == 1
        assert by_device["device-2"].event_count == 3  # counts combine; time math never does

    def test_language_passes_through_and_difficulty_is_honestly_absent(self) -> None:
        insights = derive_document_insights(
            document_id=DOCUMENT,
            sessions=[],
            events=[],
            attempts=[],
            language="en",
            difficulty=None,
        )
        assert insights.language == "en"
        assert insights.difficulty is None
