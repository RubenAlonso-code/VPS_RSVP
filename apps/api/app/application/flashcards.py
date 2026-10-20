"""Flashcard review flow: candidate review, grading, due queue, staleness (F7-04, ADR 0042).

The service is the only writer of review items (D1/D2): candidates are created inactive,
acceptance and edits are explicit transitions, grading only touches active non-stale items
and always goes through the scheduler port (D4/D5). Superseded candidates keep their content
verbatim; user-owned states are never changed implicitly (D9).
"""

from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.errors import InvalidValue
from app.domain.flashcards import Provenance, ReviewItem, ReviewState, assert_gradable, assert_transition, with_stale
from app.domain.scheduler import SchedulerPort


@dataclass(frozen=True)
class GradeEvent:
    """One grade observation, kept for delayed-retention counting (D8)."""

    document_id: str
    source_ref: str
    ordinal: int
    grade: str
    interval_days: float
    correct: bool
    graded_at: datetime


_CORRECT_GRADES = frozenset({"good", "easy"})


class InMemoryReviewItemRepository:
    """Lineage storage keyed by (document_id, source_ref); items are immutable copies."""

    def __init__(self) -> None:
        self._lineages: dict[tuple[str, str], list[ReviewItem]] = {}
        self._grade_events: list[GradeEvent] = []

    def lineage(self, document_id: str, source_ref: str) -> list[ReviewItem]:
        return list(self._lineages.get((document_id, source_ref), []))

    def all_items(self, document_id: str) -> list[ReviewItem]:
        return [item for (doc, _), items in sorted(self._lineages.items()) if doc == document_id for item in items]

    def next_ordinal(self, document_id: str, source_ref: str) -> int:
        return len(self._lineages.get((document_id, source_ref), [])) + 1

    def save(self, document_id: str, item: ReviewItem) -> None:
        items = self._lineages.setdefault((document_id, item.source_ref), [])
        for index, existing in enumerate(items):
            if existing.ordinal == item.ordinal:
                items[index] = item
                return
        items.append(item)

    def append_grade_event(self, event: GradeEvent) -> None:
        self._grade_events.append(event)

    def grade_events(self, document_id: str) -> list[GradeEvent]:
        return [event for event in self._grade_events if event.document_id == document_id]


class FlashcardService:
    """Candidate review, grading, due queue, staleness, and retention (D2, D5-D9)."""

    def __init__(self, repository: InMemoryReviewItemRepository, scheduler: SchedulerPort) -> None:
        self._repository = repository
        self._scheduler = scheduler

    # -- lookup ------------------------------------------------------------------

    def item(self, document_id: str, source_ref: str, ordinal: int) -> ReviewItem:
        for existing in self._repository.lineage(document_id, source_ref):
            if existing.ordinal == ordinal:
                return existing
        raise InvalidValue(f"no review item {source_ref}#{ordinal} for document {document_id}")

    def items(self, document_id: str) -> list[ReviewItem]:
        return self._repository.all_items(document_id)

    # -- candidate lifecycle -----------------------------------------------------

    def create_candidate(
        self,
        document_id: str,
        content_version: int,
        *,
        source_kind: str,
        source_ref: str,
        node_stable_id: str,
        span: tuple[int, int],
        front: str,
        back: str,
        provenance: Provenance,
    ) -> ReviewItem:
        """Create the next candidate in the lineage; pending candidates are superseded (D9)."""
        for pending in self._repository.lineage(document_id, source_ref):
            if pending.state is ReviewState.CANDIDATE:
                self._repository.save(document_id, replace(pending, state=ReviewState.DISCARDED))
        item = ReviewItem(
            front=front,
            back=back,
            source_kind=source_kind,
            source_ref=source_ref,
            node_stable_id=node_stable_id,
            span=span,
            content_version=content_version,
            provenance=provenance,
            ordinal=self._repository.next_ordinal(document_id, source_ref),
        )
        self._repository.save(document_id, item)
        return item

    def accept(self, document_id: str, source_ref: str, ordinal: int) -> ReviewItem:
        item = self.item(document_id, source_ref, ordinal)
        assert_transition(item.state, ReviewState.ACTIVE)
        active = replace(item, state=ReviewState.ACTIVE)
        self._repository.save(document_id, active)
        return active

    def edit(self, document_id: str, source_ref: str, ordinal: int, *, front: str, back: str) -> ReviewItem:
        """Explicit acceptance with user text: the item becomes active as user_edited (D2)."""
        item = self.item(document_id, source_ref, ordinal)
        assert_transition(item.state, ReviewState.ACTIVE)
        edited = replace(item, state=ReviewState.ACTIVE, provenance=Provenance.USER_EDITED, front=front, back=back)
        self._repository.save(document_id, edited)
        return edited

    def reject(self, document_id: str, source_ref: str, ordinal: int) -> ReviewItem:
        item = self.item(document_id, source_ref, ordinal)
        assert_transition(item.state, ReviewState.DISCARDED)
        discarded = replace(item, state=ReviewState.DISCARDED)
        self._repository.save(document_id, discarded)
        return discarded

    def suspend(self, document_id: str, source_ref: str, ordinal: int) -> ReviewItem:
        item = self.item(document_id, source_ref, ordinal)
        assert_transition(item.state, ReviewState.SUSPENDED)
        suspended = replace(item, state=ReviewState.SUSPENDED)
        self._repository.save(document_id, suspended)
        return suspended

    def resume(self, document_id: str, source_ref: str, ordinal: int) -> ReviewItem:
        item = self.item(document_id, source_ref, ordinal)
        assert_transition(item.state, ReviewState.ACTIVE)
        resumed = replace(item, state=ReviewState.ACTIVE)
        self._repository.save(document_id, resumed)
        return resumed

    # -- grading and queue ---------------------------------------------------------

    def grade(self, document_id: str, source_ref: str, ordinal: int, grade: str, now: datetime) -> ReviewItem:
        item = self.item(document_id, source_ref, ordinal)
        assert_gradable(item)
        result = self._scheduler.schedule(item, grade, now)
        graded = replace(
            item,
            ease=result.ease,
            interval_days=result.interval_days,
            due_at=result.due_at,
            algorithm=result.algorithm,
        )
        self._repository.save(document_id, graded)
        self._repository.append_grade_event(
            GradeEvent(
                document_id=document_id,
                source_ref=source_ref,
                ordinal=ordinal,
                grade=grade,
                interval_days=result.interval_days,
                correct=grade in _CORRECT_GRADES,
                graded_at=now,
            )
        )
        return graded

    def due_items(self, document_id: str, now: datetime) -> list[ReviewItem]:
        """Active, non-stale, due items ordered by (due_at, source_ref, ordinal) (D7)."""
        due = [
            item
            for item in self._repository.all_items(document_id)
            if item.state is ReviewState.ACTIVE and not item.stale and item.due_at is not None and item.due_at <= now
        ]
        return sorted(due, key=lambda item: (item.due_at, item.source_ref, item.ordinal))

    # -- staleness and retention -----------------------------------------------------

    def mark_stale_if_source_changed(
        self, document_id: str, source_ref: str, *, current_content_version: int
    ) -> list[ReviewItem]:
        """Flag every non-discarded lineage item pinned to an older source version (D6)."""
        updated: list[ReviewItem] = []
        for item in self._repository.lineage(document_id, source_ref):
            if item.content_version != current_content_version and item.state is not ReviewState.DISCARDED:
                item = with_stale(item, True)
                self._repository.save(document_id, item)
            updated.append(item)
        return updated

    def remap(self, document_id: str, source_ref: str, ordinal: int, *, new_content_version: int) -> ReviewItem:
        """Pin the item to the new source version and clear the stale flag (D6)."""
        item = self.item(document_id, source_ref, ordinal)
        remapped = replace(item, content_version=new_content_version, stale=False)
        self._repository.save(document_id, remapped)
        return remapped

    def retention_rate(self, document_id: str, *, min_interval_days: float) -> float | None:
        """Correct-recall share over grades given at a scheduled interval >= the threshold (D8)."""
        qualifying = [
            event for event in self._repository.grade_events(document_id) if event.interval_days >= min_interval_days
        ]
        if not qualifying:
            return None
        correct = sum(1 for event in qualifying if event.correct)
        return correct / len(qualifying)
