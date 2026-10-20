"""DecisionStore tests (F8-02, ADR 0044 D4, S3/S4)."""

from datetime import UTC, datetime

from app.application.adaptation import DecisionStore
from app.domain.adaptation import DecisionAction, DecisionRecord

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
LATER = NOW.replace(hour=13)


def record(action: DecisionAction = DecisionAction.HOLD, at: datetime = NOW) -> DecisionRecord:
    return DecisionRecord(
        policy_id="adapt-v1",
        action=action,
        delta_wpm=0.0,
        current_target_wpm=600.0,
        new_target_wpm=600.0,
        reasons=("test",),
        evidence=(),
        at=at,
    )


class TestEmptyStore:
    def test_unknown_reader_has_no_state(self) -> None:
        store = DecisionStore()
        assert store.last_checkpoint_index("reader-1") is None
        assert store.last_change_at("reader-1") is None
        assert store.records_for("reader-1") == []


class TestCheckpointTracking:
    def test_commit_records_the_latest_checkpoint_index(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 3, record())
        store.commit("reader-1", 7, record())
        assert store.last_checkpoint_index("reader-1") == 7

    def test_index_tracking_is_per_reader(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 5, record())
        assert store.last_checkpoint_index("reader-2") is None


class TestCooldownPersistence:
    def test_hold_does_not_move_last_change(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record(DecisionAction.HOLD, NOW))
        assert store.last_change_at("reader-1") is None

    def test_increase_sets_last_change_to_the_record_time(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record(DecisionAction.INCREASE, NOW))
        assert store.last_change_at("reader-1") == NOW

    def test_decrease_updates_last_change_to_the_newest_time(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record(DecisionAction.INCREASE, NOW))
        store.commit("reader-1", 2, record(DecisionAction.DECREASE, LATER))
        assert store.last_change_at("reader-1") == LATER

    def test_suspend_does_not_move_last_change(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record(DecisionAction.SUSPEND, NOW))
        assert store.last_change_at("reader-1") is None


class TestAppendOnlyRecords:
    def test_records_append_in_order(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record(DecisionAction.INCREASE, NOW))
        store.commit("reader-1", 2, record(DecisionAction.HOLD, LATER))
        first, second = store.records_for("reader-1")
        assert first.action is DecisionAction.INCREASE
        assert second.action is DecisionAction.HOLD

    def test_returned_lists_are_copies(self) -> None:
        store = DecisionStore()
        store.commit("reader-1", 1, record())
        returned = store.records_for("reader-1")
        returned.clear()
        assert len(store.records_for("reader-1")) == 1
