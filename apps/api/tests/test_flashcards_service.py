"""FlashcardService and repository tests (F7-04, ADR 0042 D2, D6-D9, S2, S5-S9)."""

from datetime import UTC, datetime, timedelta

import pytest
from app.application.flashcards import FlashcardService, InMemoryReviewItemRepository
from app.domain.errors import InvalidValue
from app.domain.flashcards import Provenance, ReviewState
from app.domain.scheduler import Sm2Scheduler

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DOC = "doc-1"
REF = "enrich_document:doc-1:1:2:vocabulary:0"


def make_service() -> FlashcardService:
    return FlashcardService(InMemoryReviewItemRepository(), Sm2Scheduler())


def create(service: FlashcardService, **overrides: object):
    kwargs = {
        "document_id": DOC,
        "content_version": 1,
        "source_kind": "enrichment",
        "source_ref": REF,
        "node_stable_id": "abc123",
        "span": (0, 40),
        "front": "¿Qué es la repetición espaciada?",
        "back": "Repaso distribuido en el tiempo.",
        "provenance": Provenance.AI_CANDIDATE,
    }
    kwargs.update(overrides)
    return service.create_candidate(**kwargs)  # type: ignore[arg-type]


class TestCreation:
    def test_ai_candidate_starts_in_candidate_state_never_active(self) -> None:
        item = create(make_service())
        assert item.state is ReviewState.CANDIDATE
        assert item.provenance is Provenance.AI_CANDIDATE
        assert item.ordinal == 1

    def test_deterministic_candidate_also_starts_in_candidate_state(self) -> None:
        item = create(make_service(), provenance=Provenance.DETERMINISTIC, source_kind="assessment")
        assert item.state is ReviewState.CANDIDATE
        assert item.provenance is Provenance.DETERMINISTIC


class TestAcceptance:
    def test_accept_activates_the_candidate(self) -> None:
        service = make_service()
        created = create(service)
        active = service.accept(DOC, REF, created.ordinal)
        assert active.state is ReviewState.ACTIVE

    def test_edit_activates_with_user_edited_provenance_and_new_text(self) -> None:
        service = make_service()
        created = create(service)
        edited = service.edit(DOC, REF, created.ordinal, front="nueva pregunta", back="nueva respuesta")
        assert edited.state is ReviewState.ACTIVE
        assert edited.provenance is Provenance.USER_EDITED
        assert edited.front == "nueva pregunta"
        assert edited.back == "nueva respuesta"

    def test_reject_discards_and_is_terminal(self) -> None:
        service = make_service()
        created = create(service)
        rejected = service.reject(DOC, REF, created.ordinal)
        assert rejected.state is ReviewState.DISCARDED
        with pytest.raises(InvalidValue, match="cannot transition"):
            service.accept(DOC, REF, created.ordinal)

    def test_suspend_and_resume_round_trip(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        suspended = service.suspend(DOC, REF, created.ordinal)
        assert suspended.state is ReviewState.SUSPENDED
        resumed = service.resume(DOC, REF, created.ordinal)
        assert resumed.state is ReviewState.ACTIVE

    def test_accepting_an_active_item_raises(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        with pytest.raises(InvalidValue, match="cannot transition"):
            service.accept(DOC, REF, created.ordinal)


class TestGrading:
    def test_grade_applies_the_scheduler_and_stores_the_snapshot(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        graded = service.grade(DOC, REF, created.ordinal, "good", NOW)
        assert graded.state is ReviewState.ACTIVE
        assert graded.interval_days == pytest.approx(6.0)
        assert graded.ease == pytest.approx(2.5)
        assert graded.due_at == NOW + timedelta(days=6)
        assert graded.algorithm is not None
        assert graded.algorithm.name == "srs-sm2-1"

    def test_grade_on_a_candidate_raises(self) -> None:
        service = make_service()
        created = create(service)
        with pytest.raises(InvalidValue, match="grade"):
            service.grade(DOC, REF, created.ordinal, "good", NOW)

    def test_grade_on_a_suspended_item_raises(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        service.suspend(DOC, REF, created.ordinal)
        with pytest.raises(InvalidValue, match="grade"):
            service.grade(DOC, REF, created.ordinal, "good", NOW)

    def test_unknown_grade_raises(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        with pytest.raises(InvalidValue, match="unknown grade"):
            service.grade(DOC, REF, created.ordinal, "perfect", NOW)

    def test_chained_grades_scale_the_interval_by_ease(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        service.grade(DOC, REF, created.ordinal, "good", NOW)
        graded = service.grade(DOC, REF, created.ordinal, "good", NOW + timedelta(days=6))
        assert graded.interval_days == pytest.approx(15.0)  # 6 * 2.5


class TestDueQueue:
    def test_due_returns_only_active_non_stale_due_items_in_order(self) -> None:
        service = make_service()
        early = create(service, source_ref="ref-a", front="a")
        service.accept(DOC, "ref-a", early.ordinal)
        service.grade(DOC, "ref-a", early.ordinal, "again", NOW)  # due in 1 day
        late = create(service, source_ref="ref-b", front="b")
        service.accept(DOC, "ref-b", late.ordinal)
        service.grade(DOC, "ref-b", late.ordinal, "good", NOW)  # due in 6 days
        create(service, source_ref="ref-c", front="c")  # never activated

        due = service.due_items(DOC, NOW + timedelta(days=2))
        assert [item.front for item in due] == ["a"]  # candidate out, b not due yet

        due = service.due_items(DOC, NOW + timedelta(days=7))
        assert [item.front for item in due] == ["a", "b"]  # ordered by due_at

    def test_stale_items_drop_out_of_the_due_queue(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        service.grade(DOC, REF, created.ordinal, "good", NOW)
        service.mark_stale_if_source_changed(DOC, REF, current_content_version=2)
        assert service.due_items(DOC, NOW + timedelta(days=7)) == []


class TestStaleAndRemap:
    def test_source_version_change_flags_stale(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        flagged = service.mark_stale_if_source_changed(DOC, REF, current_content_version=3)
        assert flagged[0].stale is True

    def test_same_version_leaves_items_untouched(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        flagged = service.mark_stale_if_source_changed(DOC, REF, current_content_version=1)
        assert flagged[0].stale is False

    def test_remap_pins_the_new_version_and_clears_stale(self) -> None:
        service = make_service()
        created = create(service)
        service.accept(DOC, REF, created.ordinal)
        service.mark_stale_if_source_changed(DOC, REF, current_content_version=3)
        remapped = service.remap(DOC, REF, created.ordinal, new_content_version=3)
        assert remapped.content_version == 3
        assert remapped.stale is False


class TestSupersession:
    def test_regenerated_candidate_supersedes_a_pending_one(self) -> None:
        service = make_service()
        create(service, front="primera")
        second = create(service, front="segunda")
        assert second.ordinal == 2
        assert second.state is ReviewState.CANDIDATE
        lineage = service.items(DOC)
        assert [item.ordinal for item in lineage] == [1, 2]
        # The pending candidate was superseded; its content survives verbatim.
        assert lineage[0].front == "primera"
        assert lineage[0].state is ReviewState.DISCARDED

    def test_accepted_items_survive_regeneration_untouched(self) -> None:
        service = make_service()
        first = create(service, front="aceptada")
        service.accept(DOC, REF, first.ordinal)
        second = create(service, front="regenerada")
        assert second.ordinal == 2
        lineage = service.items(DOC)
        assert lineage[0].state is ReviewState.ACTIVE  # user property, never auto-changed
        assert lineage[0].front == "aceptada"


class TestRetention:
    def test_retention_counts_correct_recall_over_qualifying_grades(self) -> None:
        service = make_service()
        for ref in ("ref-a", "ref-b", "ref-c"):
            item = create(service, source_ref=ref)
            service.accept(DOC, ref, item.ordinal)
        service.grade(DOC, "ref-a", 1, "good", NOW)  # 6-day interval, correct
        service.grade(DOC, "ref-b", 1, "again", NOW)  # 1-day interval, below threshold
        service.grade(DOC, "ref-c", 1, "easy", NOW + timedelta(days=6))  # 20.67-day interval, correct
        rate = service.retention_rate(DOC, min_interval_days=6.0)
        assert rate == pytest.approx(1.0)  # ref-b's grade does not qualify

    def test_retention_with_no_qualifying_grades_is_none(self) -> None:
        service = make_service()
        item = create(service)
        service.accept(DOC, REF, item.ordinal)
        service.grade(DOC, REF, item.ordinal, "again", NOW)  # 1-day interval
        assert service.retention_rate(DOC, min_interval_days=6.0) is None

    def test_retention_over_mixed_results(self) -> None:
        service = make_service()
        for ref in ("ref-a", "ref-b"):
            item = create(service, source_ref=ref)
            service.accept(DOC, ref, item.ordinal)
        service.grade(DOC, "ref-a", 1, "good", NOW)
        service.grade(DOC, "ref-b", 1, "hard", NOW + timedelta(days=6))  # qualifying, incorrect
        rate = service.retention_rate(DOC, min_interval_days=6.0)
        assert rate == pytest.approx(0.5)
