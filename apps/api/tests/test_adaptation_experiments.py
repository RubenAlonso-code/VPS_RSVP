"""Experiment assignment and decision-log tests (F8-01, ADR 0043 D8/D9, S9/S10)."""

from datetime import UTC, datetime

from app.application.adaptation import InMemoryDecisionLog
from app.domain.adaptation import DecisionAction, DecisionRecord
from app.domain.errors import InvalidValue
from app.domain.experiments import CONTROL_BUCKET, assign, bucket_of, is_control

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)


def record(action: DecisionAction = DecisionAction.HOLD, delta: float = 0.0) -> DecisionRecord:
    return DecisionRecord(
        policy_id="adapt-v1",
        action=action,
        delta_wpm=delta,
        current_target_wpm=600.0,
        new_target_wpm=600.0 + delta,
        reasons=("test",),
        evidence=(),
        at=NOW,
    )


class TestAssignment:
    def test_assignment_is_deterministic(self) -> None:
        assert assign("reader-1", "adapt-rollout", 4) == assign("reader-1", "adapt-rollout", 4)

    def test_assignment_stays_inside_the_bucket_range(self) -> None:
        assert all(0 <= assign(f"reader-{i}", "adapt-rollout", 4) < 4 for i in range(200))

    def test_assignment_spreads_readers_across_buckets(self) -> None:
        seen = {assign(f"reader-{i}", "adapt-rollout", 4) for i in range(200)}
        assert len(seen) >= 3  # not everything lands in one bucket

    def test_a_different_experiment_reassigns_independently(self) -> None:
        same = sum(assign(f"reader-{i}", "exp-a", 4) == assign(f"reader-{i}", "exp-b", 4) for i in range(100))
        assert same < 100  # experiments are independent dimensions

    def test_bucket_of_reports_the_control_bucket(self) -> None:
        assert bucket_of("reader-1", "adapt-rollout", 4) == assign("reader-1", "adapt-rollout", 4)

    def test_control_bucket_is_bucket_zero(self) -> None:
        assert CONTROL_BUCKET == 0

    def test_is_control_matches_the_assignment(self) -> None:
        for i in range(50):
            key = f"reader-{i}"
            assert is_control(key, "adapt-rollout", 4) == (assign(key, "adapt-rollout", 4) == CONTROL_BUCKET)

    def test_zero_buckets_raise(self) -> None:
        import pytest

        with pytest.raises(InvalidValue, match="bucket"):
            assign("reader-1", "adapt-rollout", 0)


class TestDecisionLog:
    def test_log_starts_empty_for_unknown_readers(self) -> None:
        assert InMemoryDecisionLog().records_for("reader-1") == []

    def test_records_append_in_order_per_reader(self) -> None:
        log = InMemoryDecisionLog()
        log.append("reader-1", record(delta=10.0))
        log.append("reader-1", record(action=DecisionAction.DECREASE, delta=-20.0))
        log.append("reader-2", record())
        first, second = log.records_for("reader-1")
        assert first.action is DecisionAction.HOLD
        assert second.action is DecisionAction.DECREASE
        assert len(log.records_for("reader-2")) == 1

    def test_returned_lists_are_copies_append_only(self) -> None:
        log = InMemoryDecisionLog()
        log.append("reader-1", record())
        returned = log.records_for("reader-1")
        returned.clear()
        assert len(log.records_for("reader-1")) == 1  # the log is untouched

    def test_log_cites_policy_and_timestamps_from_the_record(self) -> None:
        log = InMemoryDecisionLog()
        log.append("reader-1", record())
        assert log.records_for("reader-1")[0].policy_id == "adapt-v1"
        assert log.records_for("reader-1")[0].at == NOW
