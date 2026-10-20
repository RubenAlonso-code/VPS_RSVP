"""Adaptive timing control loop (F8-02, ADR 0044) on top of the adaptation boundary.

The store owns cooldown bookkeeping (D4): `last_change_at` moves only when a decision
actually changes the target (increase/decrease), and callers cannot forge it. The F8-01
log stays as the audit substrate for F8-03; the store adds the loop state the controller
needs: checkpoint progress, cooldown source, and append-only per-reader records.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.adaptation import (
    AdaptationPolicy,
    DecisionAction,
    DecisionInput,
    DecisionRecord,
    HumanSignal,
    SignalSnapshot,
    decide,
)
from app.domain.errors import InvalidValue


class InMemoryDecisionLog:
    """Per-reader append-only storage; callers always receive copies (F8-01 D9)."""

    def __init__(self) -> None:
        self._records: dict[str, list[DecisionRecord]] = {}

    def append(self, reader_key: str, record: DecisionRecord) -> None:
        self._records.setdefault(reader_key, []).append(record)

    def records_for(self, reader_key: str) -> list[DecisionRecord]:
        return list(self._records.get(reader_key, []))


class AdaptationEventKind(StrEnum):
    """User-initiated control transitions over the loop (ADR 0045 D2-D4)."""

    UNDO = "undo"
    PAUSE = "pause"
    RESUME = "resume"
    DISABLE = "disable"
    ENABLE = "enable"


@dataclass(frozen=True)
class AdaptationEvent:
    """One user-initiated control transition; carries no accessibility fields (D5)."""

    kind: AdaptationEventKind
    at: datetime
    detail: str


@dataclass
class _ReaderState:
    """One reader's loop state: checkpoint progress, cooldown source, and decisions."""

    last_index: int | None = None
    last_change_at: datetime | None = None
    paused: bool = False
    disabled: bool = False
    timeline: list[DecisionRecord | AdaptationEvent] = field(default_factory=list)


class DecisionStore:
    """Per-reader loop state for the controller: checkpoint index, cooldown, records (D4)."""

    def __init__(self) -> None:
        self._state: dict[str, _ReaderState] = {}

    def _reader(self, reader_key: str) -> _ReaderState:
        return self._state.setdefault(reader_key, _ReaderState())

    def last_checkpoint_index(self, reader_key: str) -> int | None:
        return self._reader(reader_key).last_index

    def last_change_at(self, reader_key: str) -> datetime | None:
        return self._reader(reader_key).last_change_at

    def is_paused(self, reader_key: str) -> bool:
        return self._reader(reader_key).paused

    def is_disabled(self, reader_key: str) -> bool:
        return self._reader(reader_key).disabled

    def pause(self, reader_key: str, at: datetime) -> None:
        """Temporarily stop automatic changes; resume is explicit (ADR 0045 D3)."""
        self._reader(reader_key).paused = True

    def resume(self, reader_key: str, at: datetime) -> None:
        self._reader(reader_key).paused = False

    def disable(self, reader_key: str, at: datetime) -> None:
        """The fixed-mode escape hatch: no decisions at all until re-enable (ADR 0045 D4)."""
        self._reader(reader_key).disabled = True
        self._reader(reader_key).paused = False

    def enable(self, reader_key: str, at: datetime) -> None:
        self._reader(reader_key).disabled = False

    def commit(self, reader_key: str, checkpoint_index: int, record: DecisionRecord) -> None:
        """Append the record and advance the loop state; only target changes move the cooldown."""
        reader = self._reader(reader_key)
        reader.last_index = checkpoint_index
        if record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE):
            reader.last_change_at = record.at
        reader.timeline.append(record)

    def records_for(self, reader_key: str) -> list[DecisionRecord]:
        return [item for item in self._reader(reader_key).timeline if isinstance(item, DecisionRecord)]

    def append_event(self, reader_key: str, event: AdaptationEvent) -> AdaptationEvent:
        self._reader(reader_key).timeline.append(event)
        return event

    def events_for(self, reader_key: str) -> list[AdaptationEvent]:
        return [item for item in self._reader(reader_key).timeline if isinstance(item, AdaptationEvent)]

    def history(self, reader_key: str) -> list[DecisionRecord | AdaptationEvent]:
        """Records and control events interleaved in append-only order (ADR 0045 D6)."""
        return list(self._reader(reader_key).timeline)


@dataclass(frozen=True)
class DecisionOutcome:
    """One evaluated checkpoint: the record plus whether it may be applied (D5)."""

    record: DecisionRecord
    applies: bool
    checkpoint_index: int


class AdaptationService:
    """User-facing controls: bounded undo, pause, disable, and history (ADR 0045 D2-D4, D6)."""

    def __init__(self, store: DecisionStore) -> None:
        self.store = store

    def undo(self, reader_key: str, at: datetime) -> AdaptationEvent:
        """Revert the last applied change to its clamped prior target and pause (D2/D3)."""
        if self.store.is_paused(reader_key) or self.store.is_disabled(reader_key):
            raise InvalidValue("nothing to undo: the loop is paused or disabled")
        last_applied: DecisionRecord | None = None
        for record in self.store.records_for(reader_key):
            if record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE):
                last_applied = record
        if last_applied is None:
            raise InvalidValue("nothing to undo: no applied change")
        self.store.pause(reader_key, at)
        return self.store.append_event(
            reader_key,
            AdaptationEvent(
                kind=AdaptationEventKind.UNDO,
                at=at,
                detail=f"pacing target restored to {last_applied.current_target_wpm:g} wpm",
            ),
        )

    def pause(self, reader_key: str, at: datetime) -> AdaptationEvent:
        self.store.pause(reader_key, at)
        return self.store.append_event(reader_key, AdaptationEvent(AdaptationEventKind.PAUSE, at, "adaptation paused"))

    def resume(self, reader_key: str, at: datetime) -> AdaptationEvent:
        self.store.resume(reader_key, at)
        return self.store.append_event(
            reader_key, AdaptationEvent(AdaptationEventKind.RESUME, at, "adaptation resumed")
        )

    def disable(self, reader_key: str, at: datetime) -> AdaptationEvent:
        self.store.disable(reader_key, at)
        return self.store.append_event(
            reader_key, AdaptationEvent(AdaptationEventKind.DISABLE, at, "adaptation disabled (fixed mode)")
        )

    def enable(self, reader_key: str, at: datetime) -> AdaptationEvent:
        self.store.enable(reader_key, at)
        return self.store.append_event(
            reader_key, AdaptationEvent(AdaptationEventKind.ENABLE, at, "adaptation enabled")
        )

    def history(self, reader_key: str) -> list[DecisionRecord | AdaptationEvent]:
        return self.store.history(reader_key)


class AdaptationController:
    """Checkpoint-gated evaluation of the adaptation boundary (D1-D5, D7).

    Simple and observable: guards answer bounded holds without calling decide(), the store
    owns the cooldown, and control-bucket readers get computed-and-logged decisions that
    carry applies=False. Nothing here rewrites a playback plan (D6).
    """

    def __init__(
        self,
        store: DecisionStore,
        policy: AdaptationPolicy,
        *,
        max_signal_age_days: float = 7.0,
        control_readers: frozenset[str] = frozenset(),
    ) -> None:
        self.store = store
        self._policy = policy
        self._max_signal_age_days = max_signal_age_days
        self._control_readers = control_readers

    def evaluate(
        self,
        reader_key: str,
        checkpoint_index: int,
        at: datetime,
        decision_input: DecisionInput,
        snapshot: SignalSnapshot,
    ) -> DecisionOutcome | None:
        """Evaluate one checkpoint; late/duplicate/out-of-order indices are ignored (D1).

        Paused and disabled readers get no decisions at all and no checkpoint advance
        (ADR 0045 D3/D4).
        """
        if self.store.is_paused(reader_key) or self.store.is_disabled(reader_key):
            return None
        last = self.store.last_checkpoint_index(reader_key)
        if last is not None and checkpoint_index <= last:
            return None
        record = self._guarded_decision(reader_key, at, decision_input, snapshot)
        self.store.commit(reader_key, checkpoint_index, record)
        applies = (
            record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE)
            and reader_key not in self._control_readers
        )
        return DecisionOutcome(record=record, applies=applies, checkpoint_index=checkpoint_index)

    def _guarded_decision(
        self,
        reader_key: str,
        at: datetime,
        decision_input: DecisionInput,
        snapshot: SignalSnapshot,
    ) -> DecisionRecord:
        """Staleness and validity guards answer holds; everything else goes through decide()."""
        human = snapshot.human
        if human is not None:
            if at - human.observed_at > timedelta(days=self._max_signal_age_days):
                return self._hold(decision_input, ("stale_signal",), at)
            if not self._signals_valid(human, snapshot):
                return self._hold(decision_input, ("invalid_signal",), at)
        effective = replace(decision_input, last_change_at=self.store.last_change_at(reader_key))
        return decide(self._policy, effective, snapshot, at)

    def _hold(self, decision_input: DecisionInput, reasons: tuple[str, ...], at: datetime) -> DecisionRecord:
        return DecisionRecord(
            policy_id=self._policy.policy_id,
            action=DecisionAction.HOLD,
            delta_wpm=0.0,
            current_target_wpm=decision_input.current_target_wpm,
            new_target_wpm=decision_input.current_target_wpm,
            reasons=reasons,
            evidence=(),
            at=at,
        )

    @staticmethod
    def _signals_valid(human: HumanSignal, snapshot: SignalSnapshot) -> bool:
        """Out-of-range signal values are invalid, not merely noisy (D3)."""
        if human.accuracy is not None and not 0.0 <= human.accuracy <= 1.0:
            return False
        if (human.measured_wpm is not None and human.measured_wpm <= 0.0) or (
            human.target_wpm is not None and human.target_wpm <= 0.0
        ):
            return False
        device = snapshot.device
        if device is not None:
            for rate in (device.frame_drop_rate, device.retry_rate):
                if rate is not None and not 0.0 <= rate <= 1.0:
                    return False
            if device.median_latency_ms is not None and device.median_latency_ms < 0.0:
                return False
        return True
