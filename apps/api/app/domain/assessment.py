"""The assessment domain (F5-02, ADR 0029): deterministic comprehension questions and attempts.

Every question links to evidence (a canonical node + span), scoring is a pure function whose result
records the rules that produced it, low-quality or stale-version questions are never served as
reliable evidence, and a short-answer question without an accepted-answer rubric refuses to score
instead of inventing precision.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class QuestionKind(StrEnum):
    """The closed question vocabulary; every kind has a deterministic rubric."""

    MULTIPLE_CHOICE = "multiple_choice"
    ORDERING = "ordering"
    MATCHING = "matching"
    SHORT_ANSWER = "short_answer"


class QuestionQuality(StrEnum):
    """The curator state; only `reviewed` questions count as reliable evidence (ADR 0029 D5)."""

    DRAFT = "draft"
    REVIEWED = "reviewed"
    RETIRED = "retired"


class AttemptStatus(StrEnum):
    """`scored` attempts are the record; `appealed` ones keep their score but are excluded from
    reliable aggregates by the consumer (F5-04's contract)."""

    SCORED = "scored"
    APPEALED = "appealed"


class InvalidQuestion(ValueError):
    """A client error: a question whose shape, evidence, or rubric is malformed."""


class UnsupportedScoring(ValueError):
    """A refusal, not an error in the usual sense: the question has no deterministic rubric."""


class InvalidAttempt(ValueError):
    """A client error: a malformed or repeated appeal, or an unknown attempt."""


MAX_PROMPT_LENGTH = 500
MAX_APPEAL_LENGTH = 500


def normalize_answer_text(text: str) -> str:
    """The deterministic short-answer normalization: casefold plus whitespace collapse."""
    return " ".join(text.casefold().split())


class EvidenceAnchor(BaseModel):
    """Where the answer lives in the document: one canonical node and a half-open byte span.

    Shape-only at the model level; the semantic rule (non-empty node, non-empty span) is the
    service's `InvalidQuestion`, so callers get the domain error rather than a validation envelope.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    node_stable_id: str
    span_start: int = Field(ge=0)
    span_end: int = Field(ge=0)


class AnswerKey(BaseModel):
    """The kind-specific rubric; exactly the fields the question's kind needs are set."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str | None = None
    sequence: tuple[str, ...] | None = None
    pairs: dict[str, str] | None = None
    accepted: tuple[str, ...] | None = None


class AttemptAnswer(BaseModel):
    """The client's submission, in the same shape vocabulary as the rubric."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str | None = None
    sequence: tuple[str, ...] | None = None
    pairs: dict[str, str] | None = None
    text: str | None = None


class AssessmentQuestion(BaseModel):
    """One curated question pinned to one canonical version's evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    question_id: str
    tenant_id: str
    document_id: str
    owner_user_id: str
    version: int = Field(ge=1)
    kind: QuestionKind
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)
    choices: tuple[str, ...] = ()
    answer: AnswerKey
    evidence: EvidenceAnchor
    quality: QuestionQuality
    scoring_version: str = "question-v1"
    created_at: datetime


class AttemptScore(BaseModel):
    """What the deterministic rubric produced, with the rules that produced it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    correct: bool
    scoring_version: str
    question_quality: QuestionQuality


ASSESSMENT_SCORING_VERSION = "assessment-scoring-v1"


def score_attempt(question: AssessmentQuestion, answer: AttemptAnswer) -> AttemptScore:
    """Score one answer deterministically; the same inputs always produce the same result.

    `short_answer` without an accepted-answer rubric raises `UnsupportedScoring` — the honest
    alternative to scoring open text with fabricated precision.
    """
    if question.kind == QuestionKind.MULTIPLE_CHOICE:
        correct = answer.label is not None and answer.label == question.answer.label
    elif question.kind == QuestionKind.ORDERING:
        correct = answer.sequence is not None and tuple(answer.sequence) == question.answer.sequence
    elif question.kind == QuestionKind.MATCHING:
        correct = answer.pairs is not None and answer.pairs == question.answer.pairs
    else:
        accepted = question.answer.accepted or ()
        if not accepted:
            raise UnsupportedScoring(
                f"question {question.question_id} has no accepted-answer rubric; open answers are not scored"
            )
        submitted = normalize_answer_text(answer.text or "")
        correct = submitted in {normalize_answer_text(accepted_text) for accepted_text in accepted}
    return AttemptScore(
        correct=correct,
        scoring_version=ASSESSMENT_SCORING_VERSION,
        question_quality=question.quality,
    )


class AssessmentAttempt(BaseModel):
    """One server-scored answer: the raw answer, the score, and the rules it was scored under."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    attempt_id: str
    tenant_id: str
    document_id: str
    user_id: str
    question_id: str
    question_version: int | None = Field(default=None, ge=1)
    answer: AttemptAnswer
    confidence: int | None = Field(default=None, ge=0, le=100)
    correct: bool
    scoring_version: str = ASSESSMENT_SCORING_VERSION
    question_quality: QuestionQuality
    status: AttemptStatus = AttemptStatus.SCORED
    appeal_reason: str | None = None
    created_at: datetime
