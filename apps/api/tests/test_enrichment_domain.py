"""Enrichment quality states and citation verification tests (F7-03, ADR 0040 D1-D3, S2/S3).

The state machine is guarded: `draft -> validated | rejected`, `validated -> accepted |
superseded`, `accepted -> superseded`; `rejected` and `superseded` are terminal and an illegal
transition raises. Citation verification is mechanical: every citation must point at an existing
canonical node, and the cited node's normalized text must overlap the claim above a fixed word
threshold — an unverified or uncited item can never reach `validated`.
"""

from __future__ import annotations

import pytest
from app.domain.enrichment import (
    EnrichmentState,
    assert_transition,
    verify_citations,
)


def test_the_state_vocabulary_is_exactly_the_plan_s_five_states() -> None:
    assert {state.value for state in EnrichmentState} == {
        "draft",
        "validated",
        "accepted",
        "rejected",
        "superseded",
    }


def test_legal_transitions_are_exactly_the_guarded_ones() -> None:
    assert assert_transition(EnrichmentState.DRAFT, EnrichmentState.VALIDATED) is None
    assert assert_transition(EnrichmentState.DRAFT, EnrichmentState.REJECTED) is None
    assert assert_transition(EnrichmentState.VALIDATED, EnrichmentState.ACCEPTED) is None
    assert assert_transition(EnrichmentState.VALIDATED, EnrichmentState.SUPERSEDED) is None
    assert assert_transition(EnrichmentState.ACCEPTED, EnrichmentState.SUPERSEDED) is None


def test_illegal_transitions_raise_instead_of_guessing() -> None:
    from app.domain.errors import InvalidValue

    with pytest.raises(InvalidValue):
        assert_transition(EnrichmentState.DRAFT, EnrichmentState.ACCEPTED)
    with pytest.raises(InvalidValue):
        assert_transition(EnrichmentState.REJECTED, EnrichmentState.VALIDATED)
    with pytest.raises(InvalidValue):
        assert_transition(EnrichmentState.SUPERSEDED, EnrichmentState.ACCEPTED)
    with pytest.raises(InvalidValue):
        assert_transition(EnrichmentState.DRAFT, EnrichmentState.DRAFT)


def _nodes() -> dict[str, str]:
    return {
        "node-1": "La lectura rápida requiere práctica deliberada y mediciones honestas del progreso.",
        "node-2": "El modelo calcula features deterministas para cada versión del documento.",
        "node-3": "Receta de cocina: hierve el agua y añade la sal.",
    }


def test_a_citation_to_an_existing_and_overlapping_node_verifies() -> None:
    result = verify_citations(
        claim="La práctica deliberada sostiene la lectura rápida.",
        citations=[("node-1", 0, 3)],
        nodes=_nodes(),
    )
    assert result.ok is True
    assert result.reason is None


def test_a_citation_to_a_missing_node_fails_existence() -> None:
    result = verify_citations(
        claim="La práctica deliberada sostiene la lectura rápida.",
        citations=[("missing-node", 0, 3)],
        nodes=_nodes(),
    )
    assert result.ok is False
    assert "missing-node" in (result.reason or "")


def test_a_citation_to_an_unrelated_node_fails_grounding() -> None:
    result = verify_citations(
        claim="La práctica deliberada sostiene la lectura rápida.",
        citations=[("node-3", 0, 3)],  # the recipe node shares no vocabulary
        nodes=_nodes(),
    )
    assert result.ok is False
    assert "node-3" in (result.reason or "")


def test_zero_citations_fails_regardless_of_the_claim() -> None:
    result = verify_citations(claim="anything", citations=[], nodes=_nodes())
    assert result.ok is False


def test_every_citation_must_pass_not_just_one() -> None:
    result = verify_citations(
        claim="La práctica deliberada sostiene la lectura rápida.",
        citations=[("node-1", 0, 3), ("node-3", 0, 3)],
        nodes=_nodes(),
    )
    assert result.ok is False
