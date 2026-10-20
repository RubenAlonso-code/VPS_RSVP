"""Pause and disable controls tests (F8-03, ADR 0045 D3/D4, S3/S4)."""

from datetime import UTC, datetime, timedelta

from app.application.adaptation import AdaptationController, DecisionStore
from app.domain.adaptation import AdaptationMode, AdaptationPolicy, DecisionInput, HumanSignal, SignalSnapshot

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)
POLICY = AdaptationPolicy()


def controller() -> AdaptationController:
    return AdaptationController(DecisionStore(), POLICY)


def evaluate(ctrl: AdaptationController, index: int, at: datetime = NOW):
    return ctrl.evaluate(
        "reader-1",
        index,
        at,
        DecisionInput(mode=AdaptationMode.ADAPTIVE, context="free_reading", current_target_wpm=600.0),
        SignalSnapshot(human=HumanSignal(observed_at=at, accuracy=0.9)),
    )


class TestPause:
    def test_paused_reader_gets_no_decisions(self) -> None:
        ctrl = controller()
        ctrl.store.pause("reader-1", NOW)
        assert evaluate(ctrl, 1) is None

    def test_paused_reader_does_not_advance_the_checkpoint(self) -> None:
        ctrl = controller()
        ctrl.store.pause("reader-1", NOW)
        evaluate(ctrl, 1)
        assert ctrl.store.last_checkpoint_index("reader-1") is None

    def test_resume_restores_decisions(self) -> None:
        ctrl = controller()
        ctrl.store.pause("reader-1", NOW)
        ctrl.store.resume("reader-1", NOW)
        assert evaluate(ctrl, 1) is not None

    def test_pause_is_per_reader(self) -> None:
        ctrl = controller()
        ctrl.store.pause("reader-1", NOW)
        assert ctrl.store.is_paused("reader-1") is True
        assert ctrl.store.is_paused("reader-2") is False

    def test_fresh_signal_after_pause_is_not_needed_to_resume(self) -> None:
        # Resume is an explicit user action, not signal-driven.
        ctrl = controller()
        ctrl.store.pause("reader-1", NOW)
        ctrl.store.resume("reader-1", NOW + 90 * DAY)
        outcome = evaluate(ctrl, 1, at=NOW + 90 * DAY)
        assert outcome is not None


class TestDisable:
    def test_disabled_reader_gets_no_decisions(self) -> None:
        ctrl = controller()
        ctrl.store.disable("reader-1", NOW)
        assert evaluate(ctrl, 1) is None

    def test_disabled_reader_does_not_advance_the_checkpoint(self) -> None:
        ctrl = controller()
        ctrl.store.disable("reader-1", NOW)
        evaluate(ctrl, 1)
        assert ctrl.store.last_checkpoint_index("reader-1") is None

    def test_enable_restores_decisions(self) -> None:
        ctrl = controller()
        ctrl.store.disable("reader-1", NOW)
        ctrl.store.enable("reader-1", NOW)
        assert evaluate(ctrl, 1) is not None

    def test_fixed_mode_still_refuses_on_its_own_after_enable(self) -> None:
        ctrl = controller()
        ctrl.store.enable("reader-1", NOW)
        outcome = ctrl.evaluate(
            "reader-1",
            1,
            NOW,
            DecisionInput(mode=AdaptationMode.FIXED, context="free_reading", current_target_wpm=600.0),
            SignalSnapshot(human=HumanSignal(observed_at=NOW, accuracy=0.9)),
        )
        assert outcome is not None
        assert outcome.record.reasons == ("adaptation_disabled",)
