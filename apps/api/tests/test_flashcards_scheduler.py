"""Scheduler unit vectors for the srs-sm2-1 adapter (F7-04, ADR 0042 D4/D5, S3/S4)."""

from datetime import UTC, datetime, timedelta

import pytest
from app.domain.errors import InvalidValue
from app.domain.flashcards import AlgorithmSnapshot, Provenance, ReviewItem, ReviewState
from app.domain.scheduler import Sm2Params, Sm2Scheduler

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)

EXPECTED_PARAMS = {
    "initial_ease": 2.5,
    "initial_again_days": 1.0,
    "initial_good_days": 6.0,
    "again_ease_delta": -0.2,
    "hard_ease_delta": -0.15,
    "easy_ease_delta": 0.15,
    "hard_multiplier": 1.2,
    "easy_multiplier": 1.3,
    "min_ease": 1.3,
}


def make_item(**overrides: object) -> ReviewItem:
    fields = {
        "front": "frente",
        "back": "dorso",
        "source_kind": "enrichment",
        "source_ref": "ref-1",
        "node_stable_id": "abc123",
        "span": (0, 10),
        "content_version": 1,
        "provenance": Provenance.AI_CANDIDATE,
    }
    fields.update(overrides)
    return ReviewItem(**fields)  # type: ignore[arg-type]


class TestSm2Vectors:
    """Deterministic vectors: (grade, prior ease, prior interval) -> (ease, interval_days)."""

    @pytest.mark.parametrize(
        ("grade", "ease", "interval_days", "expected_ease", "expected_interval"),
        [
            # First grade of a fresh item: again -> 1 day, good -> 6 days, both keep initial ease.
            ("again", None, None, 2.3, 1.0),
            ("good", None, None, 2.5, 6.0),
            ("easy", None, None, 2.65, 6.0 * 2.65 * 1.3),
            ("hard", None, None, 2.35, 6.0),
            # A graded item: good scales by ease; easy adds the multiplier on top.
            ("good", 2.5, 10.0, 2.5, 25.0),
            ("easy", 2.5, 10.0, 2.65, 10.0 * 2.65 * 1.3),
            ("hard", 2.5, 10.0, 2.35, 12.0),
            ("again", 2.5, 10.0, 2.3, 1.0),
            # Ease floor: again never drops ease below 1.3.
            ("again", 1.4, 3.0, 1.3, 1.0),
            # A hard grade on a fresh item repeats the same interval (not the scaled one).
            ("hard", 2.5, 3.0, 2.35, 3.0),
        ],
    )
    def test_vector(
        self,
        grade: str,
        ease: float | None,
        interval_days: float | None,
        expected_ease: float,
        expected_interval: float,
    ) -> None:
        item = make_item(state=ReviewState.ACTIVE, ease=ease, interval_days=interval_days)
        result = Sm2Scheduler(Sm2Params()).schedule(item, grade, NOW)
        assert result.ease == pytest.approx(expected_ease)
        assert result.interval_days == pytest.approx(expected_interval)
        assert result.due_at == NOW + timedelta(days=expected_interval)

    def test_params_are_explicit_and_frozen(self) -> None:
        params = Sm2Params()
        assert params.initial_ease == pytest.approx(2.5)
        assert params.min_ease == pytest.approx(1.3)
        with pytest.raises(Exception):  # noqa: B017 - frozen dataclass assignment
            params.initial_ease = 3.0  # type: ignore[misc]

    def test_result_carries_the_algorithm_snapshot(self) -> None:
        result = Sm2Scheduler(Sm2Params()).schedule(make_item(state=ReviewState.ACTIVE), "good", NOW)
        assert isinstance(result.algorithm, AlgorithmSnapshot)
        assert result.algorithm.name == "srs-sm2-1"
        assert result.algorithm.version == 1
        for key, value in EXPECTED_PARAMS.items():
            assert result.algorithm.params[key] == pytest.approx(value)


class TestSm2Legality:
    @pytest.mark.parametrize("grade", ["again", "hard", "good", "easy"])
    def test_all_four_grades_are_accepted(self, grade: str) -> None:
        result = Sm2Scheduler(Sm2Params()).schedule(make_item(state=ReviewState.ACTIVE), grade, NOW)
        assert result.interval_days > 0

    def test_unknown_grade_raises(self) -> None:
        with pytest.raises(InvalidValue, match="grade"):
            Sm2Scheduler(Sm2Params()).schedule(make_item(state=ReviewState.ACTIVE), "perfect", NOW)
