"""The curated assessment seed bank (F5-02, ADR 0029 D7).

A small `reviewed` question set over the canonical fixture document — the bank is not empty on day
one and the deterministic rubrics have real material to be tested against. Evidence anchors are the
fixture's exact node ids and byte spans, embedded as constants so the application never reaches
into the test tree.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.domain.assessment import (
    AnswerKey,
    AssessmentQuestion,
    EvidenceAnchor,
    QuestionKind,
    QuestionQuality,
)

# Evidence anchors from tests/fixtures/canonical/example-rich.json (node id + half-open byte span).
_PARAGRAPH = EvidenceAnchor(
    node_stable_id="372047d06d674d3cb44591fc4644374eecae30b54ccd503e414621439bff9a5d",
    span_start=29,
    span_end=75,
)
_ORDERED_LIST = EvidenceAnchor(
    node_stable_id="214e5418ee42b6fe5ca6f3fce4771df0bd30841b6b1c8925feff447d0af3e678",
    span_start=77,
    span_end=134,
)
_TABLE = EvidenceAnchor(
    node_stable_id="4666bb3012d5b155e266b38beab7d2d5baa6be84faca6b8506c0d448023f60c9",
    span_start=204,
    span_end=235,
)

_SEED_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def seed_questions(
    *, tenant_id: str, document_id: str, owner_user_id: str, version: int
) -> tuple[AssessmentQuestion, ...]:
    """The curated, reviewed seed set for one (document, version) scope."""

    def _seed(
        question_id: str,
        kind: QuestionKind,
        prompt: str,
        choices: tuple[str, ...],
        answer: AnswerKey,
        evidence: EvidenceAnchor,
    ) -> AssessmentQuestion:
        return AssessmentQuestion(
            question_id=question_id,
            tenant_id=tenant_id,
            document_id=document_id,
            owner_user_id=owner_user_id,
            version=version,
            kind=kind,
            prompt=prompt,
            choices=choices,
            answer=answer,
            evidence=evidence,
            quality=QuestionQuality.REVIEWED,
            created_at=_SEED_EPOCH,
        )

    return (
        _seed(
            "seed-mc-canonical-model",
            QuestionKind.MULTIPLE_CHOICE,
            "Which subject does the paragraph introduce?",
            ("the canonical model", "a spreadsheet", "nothing in particular"),
            AnswerKey(label="the canonical model"),
            _PARAGRAPH,
        ),
        _seed(
            "seed-order-list",
            QuestionKind.ORDERING,
            "Which sequence does the ordered list present?",
            ("First ordered item", "Nested bullet", "Second ordered item"),
            AnswerKey(sequence=("First ordered item", "Second ordered item")),
            _ORDERED_LIST,
        ),
        _seed(
            "seed-short-table-score",
            QuestionKind.SHORT_ANSWER,
            "Which is the highest score in the table?",
            (),
            AnswerKey(accepted=("9",)),
            _TABLE,
        ),
    )
