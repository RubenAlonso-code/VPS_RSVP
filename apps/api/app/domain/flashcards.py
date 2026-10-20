"""Flashcard review items and their quality state machine (F7-04, ADR 0042).

A review item is an explicit copy of a deterministic or AI candidate (D1): it snapshots the
text, the source link, and the pinned source content version. Nothing here auto-activates;
acceptance is a separate, explicit transition (D2). The scheduler adapter is swappable (D4);
this module only defines the state machine, the item shape, and grade/stale legality.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidValue


class ReviewState(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DISCARDED = "discarded"


class Provenance(StrEnum):
    AI_CANDIDATE = "ai_candidate"
    DETERMINISTIC = "deterministic"
    USER_EDITED = "user_edited"


_TRANSITIONS: dict[ReviewState, frozenset[ReviewState]] = {
    ReviewState.CANDIDATE: frozenset({ReviewState.ACTIVE, ReviewState.DISCARDED}),
    ReviewState.ACTIVE: frozenset({ReviewState.SUSPENDED, ReviewState.DISCARDED}),
    ReviewState.SUSPENDED: frozenset({ReviewState.ACTIVE, ReviewState.DISCARDED}),
    ReviewState.DISCARDED: frozenset(),
}


def assert_transition(current: ReviewState, target: ReviewState) -> None:
    """Raise unless `current -> target` is a legal review-item transition (D3)."""
    if target not in _TRANSITIONS[current]:
        raise InvalidValue(f"a review item cannot transition from {current.value} to {target.value}")


@dataclass(frozen=True)
class AlgorithmSnapshot:
    """The exact algorithm identity and parameters used for one scheduling decision (D4)."""

    name: str
    version: int
    params: Mapping[str, float]


@dataclass(frozen=True)
class ReviewItem:
    """One source-linked review item: a copy with its own quality state and scheduling (D1)."""

    front: str
    back: str
    source_kind: str
    source_ref: str
    node_stable_id: str
    span: tuple[int, int]
    content_version: int
    provenance: Provenance
    state: ReviewState = ReviewState.CANDIDATE
    ordinal: int = 1
    stale: bool = False
    algorithm: AlgorithmSnapshot | None = None
    interval_days: float | None = None
    due_at: datetime | None = None
    ease: float | None = None


def with_stale(item: ReviewItem, stale: bool) -> ReviewItem:
    """Flag (or clear) the stale mapping annotation; discarded items cannot go stale (D6)."""
    if item.state is ReviewState.DISCARDED and stale:
        raise InvalidValue("a discarded review item cannot be flagged stale")
    return replace(item, stale=stale)


def assert_gradable(item: ReviewItem) -> None:
    """Raise unless the item is active, non-stale, and therefore gradeable (D2/D6)."""
    if item.state is not ReviewState.ACTIVE:
        raise InvalidValue(f"cannot grade a review item in {item.state.value} state")
    if item.stale:
        raise InvalidValue("cannot grade a stale review item")
