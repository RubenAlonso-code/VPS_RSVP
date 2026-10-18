"""The insights domain (F5-04, ADR 0031): versioned raw measures derived on read.

There is no insight state anywhere: the derivation is a pure function over append-only sources
(reading sessions and events from F3-04, scored attempts from F5-02). Late and duplicate events
are therefore incorporated by construction, deletion is already covered by the event store's own
deletion, and every response names the exact rules that produced it via the computation version
and the metric dictionary. Time math stays inside one session (one client clock) so device clock
drift can never contaminate a learner signal; only counts are ever combined across devices.
"""

from __future__ import annotations

from itertools import pairwise

from pydantic import BaseModel, ConfigDict, Field

from app.domain.assessment import AssessmentAttempt, AttemptStatus
from app.domain.reading import ReadingEvent, ReadingEventType, ReadingSession

AGGREGATE_COMPUTATION_VERSION = "insights-aggregates-v1"
MIN_METRIC_SAMPLES = 5


class MetricSpec(BaseModel):
    """One metric dictionary entry: what it measures, where it comes from, and its caveats."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    unit: str
    source: str
    caveat: str | None = None


METRIC_DICTIONARY: tuple[MetricSpec, ...] = (
    MetricSpec(name="session_count", unit="sessions", source="registered reading sessions"),
    MetricSpec(name="event_count", unit="events", source="append-only behavior events"),
    MetricSpec(name="pause_count", unit="pauses", source="playback_paused events"),
    MetricSpec(
        name="rewind_count",
        unit="rewinds",
        source="backward token deltas between consecutive position_report events in one session",
    ),
    MetricSpec(
        name="active_minutes",
        unit="minutes",
        source="playback spans from playback_started to the next paused/ended event in one session",
        caveat="within-session clocks only; never combined across sessions or devices",
    ),
    MetricSpec(
        name="tokens_per_minute",
        unit="tokens/minute",
        source="forward token deltas between consecutive position_report events in one session",
        caveat=(
            "tokens are canonical token identity, not words; a words-per-minute estimate would be "
            "a second derived number and is deliberately not computed"
        ),
    ),
    MetricSpec(
        name="comprehension_ratio",
        unit="ratio",
        source="scored, non-appealed assessment attempts on this document's questions (F5-02)",
        caveat=(
            "each attempt records its question quality and scoring version; appealed attempts keep "
            "their score but never count as comprehension evidence"
        ),
    ),
    MetricSpec(
        name="rewind_ratio",
        unit="ratio",
        source="backward token deltas over all nonzero token deltas within one session",
    ),
    MetricSpec(
        name="pause_rate_per_10min",
        unit="pauses/10min",
        source="pause_count over active minutes",
        caveat="exploratory proxy; correlations are out of scope and no causality is claimed",
    ),
    MetricSpec(
        name="late_event_ratio",
        unit="ratio",
        source="events flagged late over all stored events",
    ),
)

_SAMPLED_METRICS = (
    "tokens_per_minute",
    "comprehension_ratio",
    "rewind_ratio",
    "pause_rate_per_10min",
    "active_minutes",
    "late_event_ratio",
)


class MetricValue(BaseModel):
    """One sampled measure with its honesty flags: missing data is `None`, never a zero."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float | None
    sample_count: int
    insufficient_sample: bool = False


class ModeBreakdown(BaseModel):
    """Per-mode counts and time math; each mode's speed comes only from its own sessions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: str
    session_count: int
    tokens_per_minute: MetricValue
    active_minutes: MetricValue


class DeviceBreakdown(BaseModel):
    """Per-device counts — the only numbers ever combined across device clocks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    device_id: str
    session_count: int
    event_count: int


class DocumentInsights(BaseModel):
    """The versioned, raw-measure snapshot of one document's reading activity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: str
    computation_version: str = AGGREGATE_COMPUTATION_VERSION
    language: str | None = None
    difficulty: str | None = Field(default=None, description="Honest absence: unknown difficulty stays None.")
    session_count: int
    event_count: int
    pause_count: int
    rewind_count: int
    metrics: dict[str, MetricValue]
    by_mode: tuple[ModeBreakdown, ...]
    by_device: tuple[DeviceBreakdown, ...]
    missing: tuple[str, ...] = ()


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _metric(values: list[float]) -> MetricValue:
    """One sampled metric: the mean, its sample count, and the small-sample flag."""
    return MetricValue(
        value=_mean(values),
        sample_count=len(values),
        insufficient_sample=0 < len(values) < MIN_METRIC_SAMPLES or len(values) == 0,
    )


def _token(payload: dict) -> int | None:
    """The canonical token ordinal, when the client reported one as a real integer."""
    token = payload.get("token")
    if isinstance(token, bool) or not isinstance(token, int):
        return None
    return token


def _session_events(events: list[ReadingEvent]) -> dict[str, list[ReadingEvent]]:
    grouped: dict[str, list[ReadingEvent]] = {}
    for event_ in events:
        grouped.setdefault(event_.session_id, []).append(event_)
    for group in grouped.values():
        group.sort(key=lambda e: (e.occurred_at, e.seq))
    return grouped


def _speed_and_rewinds(sessions_events: dict[str, list[ReadingEvent]]) -> tuple[list[float], int, int]:
    """Within-session token deltas: forward deltas become speed samples, backward ones rewinds."""
    samples: list[float] = []
    rewinds = 0
    nonzero_pairs = 0
    for group in sessions_events.values():
        reports = [e for e in group if e.type is ReadingEventType.POSITION_REPORT]
        for previous, current in pairwise(reports):
            before, after = _token(previous.payload), _token(current.payload)
            if before is None or after is None:
                continue
            seconds = (current.occurred_at - previous.occurred_at).total_seconds()
            if seconds <= 0:
                continue
            delta = after - before
            if delta == 0:
                continue
            nonzero_pairs += 1
            if delta < 0:
                rewinds += 1
            else:
                samples.append(delta / seconds * 60)
    return samples, rewinds, nonzero_pairs


def _active_spans(sessions_events: dict[str, list[ReadingEvent]]) -> list[float]:
    """Seconds between each playback_started and the next paused/ended event, per session."""
    spans: list[float] = []
    for group in sessions_events.values():
        started_at: tuple[float, ReadingEvent] | None = None
        for event_ in group:
            if event_.type is ReadingEventType.PLAYBACK_STARTED:
                started_at = (event_.occurred_at.timestamp(), event_)
            elif event_.type in (ReadingEventType.PLAYBACK_PAUSED, ReadingEventType.PLAYBACK_ENDED):
                if started_at is not None and event_.occurred_at.timestamp() > started_at[0]:
                    spans.append(event_.occurred_at.timestamp() - started_at[0])
                started_at = None
    return spans


def derive_document_insights(
    *,
    document_id: str,
    sessions: list[ReadingSession],
    events: list[ReadingEvent],
    attempts: list[AssessmentAttempt],
    language: str | None = None,
    difficulty: str | None = None,
) -> DocumentInsights:
    """Derive the versioned snapshot. Pure: the same sources always produce the same numbers."""
    sessions_events = _session_events(events)
    speed_samples, rewinds, nonzero_pairs = _speed_and_rewinds(sessions_events)
    spans = _active_spans(sessions_events)
    active_minutes = sum(spans) / 60 if spans else None
    pause_count = sum(1 for e in events if e.type is ReadingEventType.PLAYBACK_PAUSED)
    scored = [a for a in attempts if a.status is AttemptStatus.SCORED]
    correct = sum(1 for a in scored if a.correct)

    pause_rate: list[float] = []
    if active_minutes and pause_count:
        pause_rate = [pause_count / (active_minutes / 10)]

    metrics: dict[str, MetricValue] = {
        "tokens_per_minute": _metric(speed_samples),
        "comprehension_ratio": _metric([1.0 if a.correct else 0.0 for a in scored]),
        "rewind_ratio": _metric([0.0] * (nonzero_pairs - rewinds) + [1.0] * rewinds),
        "pause_rate_per_10min": _metric(pause_rate),
        "active_minutes": MetricValue(
            value=active_minutes,
            sample_count=len(spans),
            insufficient_sample=0 < len(spans) < MIN_METRIC_SAMPLES or len(spans) == 0,
        ),
        "late_event_ratio": _metric([1.0 if e.is_late else 0.0 for e in events]),
    }
    # Comprehension overrides keep exact sample semantics: the appeal exclusion is already applied.
    metrics["comprehension_ratio"] = MetricValue(
        value=correct / len(scored) if scored else None,
        sample_count=len(scored),
        insufficient_sample=len(scored) < MIN_METRIC_SAMPLES,
    )

    by_mode: list[ModeBreakdown] = []
    for mode in sorted({s.mode.value for s in sessions}):
        mode_sessions = [s for s in sessions if s.mode.value == mode]
        mode_events = _session_events([e for e in events if e.session_id in {s.session_id for s in mode_sessions}])
        mode_speed, _, _ = _speed_and_rewinds(mode_events)
        mode_spans = _active_spans(mode_events)
        by_mode.append(
            ModeBreakdown(
                mode=mode,
                session_count=len(mode_sessions),
                tokens_per_minute=_metric(mode_speed),
                active_minutes=MetricValue(
                    value=sum(mode_spans) / 60 if mode_spans else None,
                    sample_count=len(mode_spans),
                    insufficient_sample=0 < len(mode_spans) < MIN_METRIC_SAMPLES or len(mode_spans) == 0,
                ),
            )
        )

    by_device: list[DeviceBreakdown] = []
    for device_id in sorted({e.device_id for e in events} | {s.device_id for s in sessions}):
        device_sessions = [s for s in sessions if s.device_id == device_id]
        by_device.append(
            DeviceBreakdown(
                device_id=device_id,
                session_count=len(device_sessions),
                event_count=sum(1 for e in events if e.device_id == device_id),
            )
        )

    missing = tuple(name for name in _SAMPLED_METRICS if metrics[name].sample_count == 0)
    return DocumentInsights(
        document_id=document_id,
        language=language,
        difficulty=difficulty,
        session_count=len(sessions),
        event_count=len(events),
        pause_count=pause_count,
        rewind_count=rewinds,
        metrics=metrics,
        by_mode=tuple(by_mode),
        by_device=tuple(by_device),
        missing=missing,
    )


def pool_metric(values: tuple[MetricValue, ...], *, total: bool = False) -> MetricValue:
    """Pool per-document metrics into one honest aggregate.

    Means and ratios pool exactly by weighting each document's value with its sample count (every
    speed sample is within-session, so pooling never mixes device clocks). Totals (`total=True`)
    sum instead — active minutes across documents is a total, not a mean.
    """
    sample_count = sum(m.sample_count for m in values)
    pairs = [(m.value, m.sample_count) for m in values if m.sample_count > 0 and m.value is not None]
    if not pairs:
        return MetricValue(value=None, sample_count=sample_count, insufficient_sample=True)
    value = sum(v for v, _ in pairs) if total else sum(v * w for v, w in pairs) / sum(w for _, w in pairs)
    return MetricValue(
        value=value,
        sample_count=sample_count,
        insufficient_sample=sample_count < MIN_METRIC_SAMPLES,
    )


class LanguageOverview(BaseModel):
    """One language's roll-up: pooled measures, never cross-user comparisons."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    language: str | None = Field(description="None when no canonical version names a language.")
    document_count: int
    session_count: int
    tokens_per_minute: MetricValue
    comprehension_ratio: MetricValue
    active_minutes: MetricValue


class ModeOverview(BaseModel):
    """One mode's roll-up across the user's documents."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: str
    document_count: int
    session_count: int
    tokens_per_minute: MetricValue


class OverviewInsights(BaseModel):
    """The per-user roll-up across documents: same honesty rules as a document snapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    computation_version: str = AGGREGATE_COMPUTATION_VERSION
    document_count: int
    session_count: int
    metrics: dict[str, MetricValue]
    by_language: tuple[LanguageOverview, ...]
    by_mode: tuple[ModeOverview, ...]
    missing: tuple[str, ...] = ()
