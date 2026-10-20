"""Undo, control events, history, and the accessibility pin (F8-03, ADR 0045 D2/D5/D6, S2/S5/S6)."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from app.application.adaptation import (
    AdaptationController,
    AdaptationEvent,
    AdaptationEventKind,
    AdaptationService,
    DecisionStore,
)
from app.domain.adaptation import (
    AdaptationMode,
    AdaptationPolicy,
    DecisionAction,
    DecisionInput,
    DecisionRecord,
    HumanSignal,
    SignalSnapshot,
)
from app.domain.errors import InvalidValue

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)
POLICY = AdaptationPolicy()


def make_loop() -> tuple[AdaptationController, AdaptationService]:
    store = DecisionStore()
    return AdaptationController(store, POLICY), AdaptationService(store)


def evaluate(ctrl: AdaptationController, index: int, at: datetime, target: float = 600.0):
    return ctrl.evaluate(
        "reader-1",
        index,
        at,
        DecisionInput(mode=AdaptationMode.ADAPTIVE, context="free_reading", current_target_wpm=target),
        SignalSnapshot(human=HumanSignal(observed_at=at, accuracy=0.9)),
    )


def applied_increase(ctrl: AdaptationController, index: int, at: datetime) -> DecisionRecord:
    outcome = evaluate(ctrl, index, at)
    assert outcome is not None and outcome.record.action is DecisionAction.INCREASE
    return outcome.record


class TestUndo:
    def test_undo_with_no_applied_change_raises(self) -> None:
        _, service = make_loop()
        with pytest.raises(InvalidValue, match="nothing to undo"):
            service.undo("reader-1", NOW)

    def test_undo_restores_the_prior_bounded_target(self) -> None:
        ctrl, service = make_loop()
        change = applied_increase(ctrl, 1, NOW)  # 600 -> 610
        event = service.undo("reader-1", NOW + DAY)
        assert event.kind is AdaptationEventKind.UNDO
        assert f"{change.current_target_wpm:g}" in event.detail  # 600, the clamped prior target

    def test_undo_restores_after_a_decrease_too(self) -> None:
        ctrl, service = make_loop()
        outcome = ctrl.evaluate(
            "reader-1",
            1,
            NOW,
            DecisionInput(mode=AdaptationMode.ADAPTIVE, context="free_reading", current_target_wpm=600.0),
            SignalSnapshot(human=HumanSignal(observed_at=NOW, accuracy=0.5)),
        )
        assert outcome is not None and outcome.record.action is DecisionAction.DECREASE  # 600 -> 580
        event = service.undo("reader-1", NOW + DAY)
        assert "600" in event.detail

    def test_undo_pauses_the_loop_until_resume(self) -> None:
        ctrl, service = make_loop()
        applied_increase(ctrl, 1, NOW)
        service.undo("reader-1", NOW + DAY)
        assert evaluate(ctrl, 2, NOW + 2 * DAY) is None  # paused: no new decisions
        service.resume("reader-1", NOW + 3 * DAY)
        assert evaluate(ctrl, 3, NOW + 4 * DAY) is not None

    def test_undo_never_edits_history(self) -> None:
        ctrl, service = make_loop()
        applied_increase(ctrl, 1, NOW)
        records_before = ctrl.store.records_for("reader-1")
        service.undo("reader-1", NOW + DAY)
        assert ctrl.store.records_for("reader-1") == records_before  # append-only, unedited

    def test_second_undo_raises_while_paused(self) -> None:
        ctrl, service = make_loop()
        applied_increase(ctrl, 1, NOW)
        service.undo("reader-1", NOW + DAY)
        with pytest.raises(InvalidValue, match="nothing to undo"):
            service.undo("reader-1", NOW + 2 * DAY)


class TestControlEvents:
    def test_every_control_transition_appends_its_event(self) -> None:
        _, service = make_loop()
        service.pause("reader-1", NOW)
        service.resume("reader-1", NOW + DAY)
        service.disable("reader-1", NOW + 2 * DAY)
        service.enable("reader-1", NOW + 3 * DAY)
        kinds = [event.kind for event in service.store.events_for("reader-1")]
        assert kinds == [
            AdaptationEventKind.PAUSE,
            AdaptationEventKind.RESUME,
            AdaptationEventKind.DISABLE,
            AdaptationEventKind.ENABLE,
        ]

    def test_service_wrappers_set_the_store_flags(self) -> None:
        _, service = make_loop()
        service.pause("reader-1", NOW)
        assert service.store.is_paused("reader-1") is True
        service.resume("reader-1", NOW)
        assert service.store.is_paused("reader-1") is False
        service.disable("reader-1", NOW)
        assert service.store.is_disabled("reader-1") is True
        service.enable("reader-1", NOW)
        assert service.store.is_disabled("reader-1") is False


class TestHistory:
    def test_history_interleaves_records_and_events_in_order(self) -> None:
        ctrl, service = make_loop()
        applied_increase(ctrl, 1, NOW)
        service.undo("reader-1", NOW + DAY)
        history = service.history("reader-1")
        assert isinstance(history[0], DecisionRecord)
        assert isinstance(history[1], AdaptationEvent)
        assert history[1].kind is AdaptationEventKind.UNDO

    def test_history_hands_out_copies(self) -> None:
        _, service = make_loop()
        service.pause("reader-1", NOW)
        returned = service.history("reader-1")
        returned.clear()
        assert len(service.history("reader-1")) == 1


class TestAccessibilityPin:
    """The loop's write surface is the pacing target only (ADR 0045 D5, S6)."""

    def test_decision_records_carry_no_accessibility_fields(self) -> None:
        assert {field.name for field in dataclasses.fields(DecisionRecord)} == {
            "policy_id",
            "action",
            "delta_wpm",
            "current_target_wpm",
            "new_target_wpm",
            "reasons",
            "evidence",
            "at",
        }

    def test_adaptation_events_carry_no_accessibility_fields(self) -> None:
        assert {field.name for field in dataclasses.fields(AdaptationEvent)} == {"kind", "at", "detail"}
