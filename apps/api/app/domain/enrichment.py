"""Grounded enrichment: quality states and citation verification (F7-03, ADR 0040 D1-D3).

The state machine is guarded and total (D3): `draft -> validated | rejected`, `validated ->
accepted | superseded`, `accepted -> superseded`; `rejected` and `superseded` are terminal, and an
illegal transition raises instead of guessing. Citation verification is mechanical (D1/D2): every
citation must point at an existing canonical node and the cited node's normalized text must
overlap the claim above a fixed word-overlap threshold — an honest heuristic, not entailment. An
uncited or unverified item can never reach `validated`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.domain.errors import InvalidValue

# The grounding threshold is a named constant on purpose (ADR 0040 D2): tightening it is a
# schema-version change, never a silent edit.
GROUNDING_OVERLAP_THRESHOLD = 0.2

_WORD = re.compile(r"\w+")

_TRANSITIONS: dict[EnrichmentState, frozenset[EnrichmentState]] = {}


class EnrichmentState(StrEnum):
    """The quality states the plan names, exactly (S3)."""

    DRAFT = "draft"
    VALIDATED = "validated"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


_TRANSITIONS = {
    EnrichmentState.DRAFT: frozenset({EnrichmentState.VALIDATED, EnrichmentState.REJECTED}),
    EnrichmentState.VALIDATED: frozenset({EnrichmentState.ACCEPTED, EnrichmentState.SUPERSEDED}),
    EnrichmentState.ACCEPTED: frozenset({EnrichmentState.SUPERSEDED}),
    EnrichmentState.REJECTED: frozenset(),
    EnrichmentState.SUPERSEDED: frozenset(),
}


def assert_transition(current: EnrichmentState, target: EnrichmentState) -> None:
    """Raise unless `current -> target` is a legal enrichment transition (D3)."""
    if target not in _TRANSITIONS[current]:
        raise InvalidValue(f"an enrichment item cannot transition from {current.value} to {target.value}")


@dataclass(frozen=True, slots=True)
class CitationCheck:
    """The outcome of mechanically verifying one item's citations (D1/D2)."""

    ok: bool
    reason: str | None = None


def _words(text: str) -> set[str]:
    return {word.lower() for word in _WORD.findall(text)}


def verify_citations(
    *,
    claim: str,
    citations: list[tuple[str, int, int]],
    nodes: dict[str, str],
    threshold: float = GROUNDING_OVERLAP_THRESHOLD,
) -> CitationCheck:
    """Verify every citation: existence in `nodes`, then word overlap with the claim (D1/D2).

    `nodes` maps node_stable_id to the node's normalized text for the generated-from version.
    Every citation must pass — one bad citation rejects the whole item, because a partially
    grounded claim is still ungrounded where it is not grounded.
    """
    if not citations:
        return CitationCheck(ok=False, reason="no citations: an uncited item is never validated")
    claim_words = _words(claim)
    for node_id, _start, _end in citations:
        node_text = nodes.get(node_id)
        if node_text is None:
            return CitationCheck(ok=False, reason=f"citation to unknown node {node_id!r}")
        node_words = _words(node_text)
        if not claim_words or not node_words:
            return CitationCheck(ok=False, reason=f"citation {node_id!r} has no overlap with the claim")
        overlap = len(claim_words & node_words) / len(claim_words | node_words)
        if overlap < threshold:
            return CitationCheck(
                ok=False,
                reason=f"citation {node_id!r} grounds only {overlap:.2f} of the claim (threshold {threshold})",
            )
    return CitationCheck(ok=True, reason=None)
