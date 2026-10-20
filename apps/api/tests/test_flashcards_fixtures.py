"""Adversarial fixtures for the flashcard flow (F7-04, ADR 0042, plan acceptance criteria S10).

Scenario-shaped cases over the built service, mirroring the F7-03 fixture discipline: what a
regeneration pipeline, a grader, and a stale source are allowed to do - and what must fail.
"""

from datetime import UTC, datetime, timedelta

import pytest
from app.application.flashcards import FlashcardService, InMemoryReviewItemRepository
from app.domain.errors import InvalidValue
from app.domain.flashcards import Provenance, ReviewState
from app.domain.scheduler import Sm2Scheduler

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DOC = "doc-1"
ENRICH_REF = "enrich_document:doc-1:1:2:vocabulary:0"
QUESTION_REF = "assessment:question:41:v1"


def make_service() -> FlashcardService:
    return FlashcardService(InMemoryReviewItemRepository(), Sm2Scheduler())


def ai_candidate(service: FlashcardService, **overrides: object):
    kwargs = {
        "document_id": DOC,
        "content_version": 1,
        "source_kind": "enrichment",
        "source_ref": ENRICH_REF,
        "node_stable_id": "abc123",
        "span": (0, 40),
        "front": "¿Qué es la repetición espaciada?",
        "back": "Repaso distribuido en el tiempo.",
        "provenance": Provenance.AI_CANDIDATE,
    }
    kwargs.update(overrides)
    return service.create_candidate(**kwargs)  # type: ignore[arg-type]


def deterministic_candidate(service: FlashcardService, **overrides: object):
    kwargs = {
        "document_id": DOC,
        "content_version": 1,
        "source_kind": "assessment",
        "source_ref": QUESTION_REF,
        "node_stable_id": "def456",
        "span": (100, 180),
        "front": "¿Cuál es el efecto del repaso distribuido?",
        "back": "Mejora la retención a largo plazo.",
        "provenance": Provenance.DETERMINISTIC,
    }
    kwargs.update(overrides)
    return service.create_candidate(**kwargs)  # type: ignore[arg-type]


class TestNeverAutoActive:
    def test_ai_candidate_is_never_active_and_never_due(self) -> None:
        service = make_service()
        ai_candidate(service)
        assert all(item.state is ReviewState.CANDIDATE for item in service.items(DOC))
        assert service.due_items(DOC, NOW + timedelta(days=365)) == []

    def test_deterministic_candidate_is_also_never_active(self) -> None:
        service = make_service()
        deterministic_candidate(service)
        assert all(item.state is ReviewState.CANDIDATE for item in service.items(DOC))
        assert service.due_items(DOC, NOW + timedelta(days=365)) == []

    def test_ai_output_cannot_be_graded_before_acceptance(self) -> None:
        service = make_service()
        created = ai_candidate(service)
        with pytest.raises(InvalidValue, match="candidate"):
            service.grade(DOC, ENRICH_REF, created.ordinal, "good", NOW)
        # Nothing persisted: no scheduling, no grade event.
        assert service.item(DOC, ENRICH_REF, created.ordinal).due_at is None
        assert service.retention_rate(DOC, min_interval_days=0.0) is None


class TestSourceLinkage:
    def test_every_item_carries_source_and_quality_identity(self) -> None:
        service = make_service()
        created = ai_candidate(service)
        assert created.source_kind == "enrichment"
        assert created.source_ref == ENRICH_REF
        assert created.node_stable_id == "abc123"
        assert created.span == (0, 40)
        assert created.content_version == 1
        assert created.state is ReviewState.CANDIDATE

    def test_edits_apply_to_the_copy_never_to_another_lineage_item(self) -> None:
        service = make_service()
        created = ai_candidate(service)
        service.accept(DOC, ENRICH_REF, created.ordinal)  # ordinal 1, user-owned now
        second = ai_candidate(service)  # regenerated candidate, ordinal 2
        edited = service.edit(DOC, ENRICH_REF, second.ordinal, front="editada", back="también")
        first = service.item(DOC, ENRICH_REF, 1)
        assert edited.front == "editada"
        assert edited.provenance is Provenance.USER_EDITED
        assert first.front == "¿Qué es la repetición espaciada?"  # accepted copy untouched


class TestSourceVersionChange:
    def test_regeneration_pipeline_marks_stale_and_blocks_grading(self) -> None:
        service = make_service()
        created = ai_candidate(service)
        service.accept(DOC, ENRICH_REF, created.ordinal)
        service.grade(DOC, ENRICH_REF, created.ordinal, "good", NOW)

        # The source document is corrected; its content version moves to 2.
        service.mark_stale_if_source_changed(DOC, ENRICH_REF, current_content_version=2)
        stale = service.item(DOC, ENRICH_REF, created.ordinal)
        assert stale.stale is True
        assert stale.due_at is not None  # scheduling survives; the queue is what filters
        assert service.due_items(DOC, stale.due_at) == []
        with pytest.raises(InvalidValue, match="stale"):
            service.grade(DOC, ENRICH_REF, created.ordinal, "good", NOW)

    def test_remap_restores_the_due_queue(self) -> None:
        service = make_service()
        created = ai_candidate(service)
        service.accept(DOC, ENRICH_REF, created.ordinal)
        service.grade(DOC, ENRICH_REF, created.ordinal, "good", NOW)
        service.mark_stale_if_source_changed(DOC, ENRICH_REF, current_content_version=2)
        remapped = service.remap(DOC, ENRICH_REF, created.ordinal, new_content_version=2)
        assert remapped.stale is False
        assert service.due_items(DOC, NOW + timedelta(days=7)) == [remapped]

    def test_discarded_items_are_never_flagged_stale(self) -> None:
        service = make_service()
        created = deterministic_candidate(service)
        service.reject(DOC, QUESTION_REF, created.ordinal)
        result = service.mark_stale_if_source_changed(DOC, QUESTION_REF, current_content_version=9)
        assert result[0].stale is False
        assert result[0].state is ReviewState.DISCARDED


class TestSupersessionFixture:
    def test_regeneration_keeps_prior_content_verbatim_and_queryable(self) -> None:
        service = make_service()
        ai_candidate(service, front="definición original", back="texto original")
        ai_candidate(service, front="definición regenerada")
        first, second = service.items(DOC)
        assert (first.front, first.back) == ("definición original", "texto original")
        assert first.state is ReviewState.DISCARDED  # pending candidate, superseded
        assert second.front == "definición regenerada"
        assert second.state is ReviewState.CANDIDATE

    def test_an_accepted_item_survives_regeneration_without_implicit_changes(self) -> None:
        service = make_service()
        accepted = ai_candidate(service, front="aceptada por el usuario")
        service.accept(DOC, ENRICH_REF, accepted.ordinal)
        service.grade(DOC, ENRICH_REF, accepted.ordinal, "good", NOW)
        ai_candidate(service, front="regenerada")
        lineage = service.items(DOC)
        assert lineage[0].state is ReviewState.ACTIVE
        assert lineage[0].interval_days == pytest.approx(6.0)  # user's scheduling intact
        assert lineage[1].state is ReviewState.CANDIDATE
