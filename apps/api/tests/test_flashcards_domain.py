"""Domain tests for flashcard review items (F7-04, ADR 0042 D1-D3, D6, S1/S2/S8)."""

import dataclasses

import pytest
from app.domain.errors import InvalidValue
from app.domain.flashcards import (
    AlgorithmSnapshot,
    Provenance,
    ReviewItem,
    ReviewState,
    assert_gradable,
    assert_transition,
    with_stale,
)


def make_item(**overrides: object) -> ReviewItem:
    fields = {
        "front": "¿Qué es la repetición espaciada?",
        "back": "Una técnica de repaso distribuido.",
        "source_kind": "enrichment",
        "source_ref": "enrich_document:doc-1:1:2:vocabulary:0",
        "node_stable_id": "abc123",
        "span": (0, 40),
        "content_version": 1,
        "provenance": Provenance.AI_CANDIDATE,
    }
    fields.update(overrides)
    return ReviewItem(**fields)  # type: ignore[arg-type]


class TestStateMachine:
    def test_state_values(self) -> None:
        assert {state.value for state in ReviewState} == {
            "candidate",
            "active",
            "suspended",
            "discarded",
        }

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (ReviewState.CANDIDATE, ReviewState.ACTIVE),
            (ReviewState.CANDIDATE, ReviewState.DISCARDED),
            (ReviewState.ACTIVE, ReviewState.SUSPENDED),
            (ReviewState.ACTIVE, ReviewState.DISCARDED),
            (ReviewState.SUSPENDED, ReviewState.ACTIVE),
            (ReviewState.SUSPENDED, ReviewState.DISCARDED),
        ],
    )
    def test_legal_transitions(self, current: ReviewState, target: ReviewState) -> None:
        assert assert_transition(current, target) is None

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (ReviewState.CANDIDATE, ReviewState.SUSPENDED),
            (ReviewState.CANDIDATE, ReviewState.CANDIDATE),
            (ReviewState.ACTIVE, ReviewState.CANDIDATE),
            (ReviewState.ACTIVE, ReviewState.ACTIVE),
            (ReviewState.SUSPENDED, ReviewState.SUSPENDED),
            (ReviewState.DISCARDED, ReviewState.ACTIVE),
            (ReviewState.DISCARDED, ReviewState.DISCARDED),
        ],
    )
    def test_illegal_transitions_raise(self, current: ReviewState, target: ReviewState) -> None:
        with pytest.raises(InvalidValue, match="cannot transition"):
            assert_transition(current, target)


class TestReviewItem:
    def test_new_item_starts_as_candidate_and_unscheduled(self) -> None:
        item = make_item()
        assert item.state is ReviewState.CANDIDATE
        assert item.stale is False
        assert item.ordinal == 1
        assert item.algorithm is None
        assert item.interval_days is None
        assert item.due_at is None
        assert item.ease is None

    def test_item_is_frozen(self) -> None:
        item = make_item()
        with pytest.raises(dataclasses.FrozenInstanceError):
            item.state = ReviewState.ACTIVE  # type: ignore[misc]

    def test_provenance_values(self) -> None:
        assert {provenance.value for provenance in Provenance} == {
            "ai_candidate",
            "deterministic",
            "user_edited",
        }


class TestStaleFlag:
    def test_flag_and_clear_stale(self) -> None:
        item = make_item()
        flagged = with_stale(item, True)
        assert flagged.stale is True
        assert flagged.front == item.front
        assert flagged.content_version == item.content_version
        cleared = with_stale(flagged, False)
        assert cleared.stale is False

    def test_flag_on_discarded_raises(self) -> None:
        item = make_item(state=ReviewState.DISCARDED)
        with pytest.raises(InvalidValue, match="stale"):
            with_stale(item, True)


class TestGradable:
    def test_active_non_stale_item_is_gradable(self) -> None:
        item = make_item(state=ReviewState.ACTIVE)
        assert assert_gradable(item) is None

    @pytest.mark.parametrize("state", [ReviewState.CANDIDATE, ReviewState.SUSPENDED, ReviewState.DISCARDED])
    def test_non_active_states_cannot_be_graded(self, state: ReviewState) -> None:
        item = make_item(state=state)
        with pytest.raises(InvalidValue, match="grade"):
            assert_gradable(item)

    def test_stale_active_item_cannot_be_graded(self) -> None:
        item = with_stale(make_item(state=ReviewState.ACTIVE), True)
        with pytest.raises(InvalidValue, match="stale"):
            assert_gradable(item)


class TestAlgorithmSnapshot:
    def test_snapshot_is_frozen_and_holds_identity_and_params(self) -> None:
        snapshot = AlgorithmSnapshot(name="srs-sm2-1", version=1, params={"ease": 2.5})
        assert snapshot.name == "srs-sm2-1"
        with pytest.raises(dataclasses.FrozenInstanceError):
            snapshot.params = {}  # type: ignore[misc]
