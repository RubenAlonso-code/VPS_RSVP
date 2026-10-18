"""The assessment API (F5-02, ADR 0029): curated questions, deterministic scoring, appeals.

Every route is owner-scoped to the document. Serving is honest by construction: the listing returns
only reviewed questions whose evidence matches the requested canonical version; scoring is
server-side and deterministic; appeals mark attempts without rewriting history.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.reading import request_id_of
from app.api.security import ActorDep, WriterDep
from app.application.assessment import AssessmentService
from app.domain.assessment import (
    AnswerKey,
    AssessmentAttempt,
    AssessmentQuestion,
    AttemptAnswer,
    EvidenceAnchor,
    InvalidAttempt,
    InvalidQuestion,
    UnsupportedScoring,
)
from app.domain.errors import AuthorizationDenied

router = APIRouter()

_FORBIDDEN_DETAIL = "forbidden"


def _service(request: Request) -> AssessmentService:
    service = getattr(request.app.state, "assessment_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="assessment service unavailable")
    return service


class EvidenceView(BaseModel):
    """The question's evidence anchor: one node and a half-open byte span into the original."""

    model_config = ConfigDict(extra="forbid")

    node_stable_id: str
    span_start: int = Field(ge=0)
    span_end: int = Field(ge=0)


class AnswerKeyView(BaseModel):
    """The kind-specific rubric; only the fields the kind needs are set."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    sequence: list[str] | None = None
    pairs: dict[str, str] | None = None
    accepted: list[str] | None = None


class AttemptAnswerView(BaseModel):
    """The client's submission, in the same shape vocabulary as the rubric."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    sequence: list[str] | None = None
    pairs: dict[str, str] | None = None
    text: str | None = None


class QuestionView(BaseModel):
    """One question with its evidence anchor, quality, and rubric."""

    model_config = ConfigDict(extra="forbid")

    question_id: str
    document_id: str
    version: int
    kind: str
    prompt: str
    choices: list[str]
    answer: AnswerKeyView
    evidence: EvidenceView
    quality: str
    scoring_version: str
    created_at: str


class CreateQuestionRequest(BaseModel):
    """A curator act: the rubric shape must match the kind, and `reviewed` is explicit."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(description="'multiple_choice', 'ordering', 'matching', or 'short_answer'.")
    prompt: str = Field(min_length=1, max_length=500)
    version: int = Field(ge=1, description="The canonical version the evidence spans belong to.")
    evidence: EvidenceView
    choices: list[str] = Field(default_factory=list)
    answer: AnswerKeyView
    quality: str = Field(description="'draft', 'reviewed', or 'retired'.")


class SubmitAttemptRequest(BaseModel):
    """One answer submission; the server scores it and reports correctness."""

    model_config = ConfigDict(extra="forbid")

    answer: AttemptAnswerView
    confidence: int | None = Field(default=None, ge=0, le=100, description="Raw self-report signal.")


class AttemptView(BaseModel):
    """One scored attempt with the rules it was scored under and its appeal state."""

    model_config = ConfigDict(extra="forbid")

    attempt_id: str
    question_id: str
    question_version: int | None
    correct: bool
    scoring_version: str
    question_quality: str
    status: str
    appeal_reason: str | None
    confidence: int | None
    created_at: str


class AppealRequest(BaseModel):
    """Why the learner disputes an attempt; the score stands, reliability does not."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


def _evidence_view(evidence: EvidenceAnchor) -> EvidenceView:
    return EvidenceView(
        node_stable_id=evidence.node_stable_id,
        span_start=evidence.span_start,
        span_end=evidence.span_end,
    )


def _answer_key_view(answer: AnswerKey) -> AnswerKeyView:
    return AnswerKeyView(
        label=answer.label,
        sequence=list(answer.sequence) if answer.sequence else None,
        pairs=answer.pairs,
        accepted=list(answer.accepted) if answer.accepted else None,
    )


def _question_view(question: AssessmentQuestion) -> QuestionView:
    return QuestionView(
        question_id=question.question_id,
        document_id=question.document_id,
        version=question.version,
        kind=question.kind.value,
        prompt=question.prompt,
        choices=list(question.choices),
        answer=_answer_key_view(question.answer),
        evidence=_evidence_view(question.evidence),
        quality=question.quality.value,
        scoring_version=question.scoring_version,
        created_at=question.created_at.isoformat(),
    )


def _attempt_view(attempt: AssessmentAttempt) -> AttemptView:
    return AttemptView(
        attempt_id=attempt.attempt_id,
        question_id=attempt.question_id,
        question_version=attempt.question_version,
        correct=attempt.correct,
        scoring_version=attempt.scoring_version,
        question_quality=attempt.question_quality.value,
        status=attempt.status.value,
        appeal_reason=attempt.appeal_reason,
        confidence=attempt.confidence,
        created_at=attempt.created_at.isoformat(),
    )


def _attempt_answer(body: SubmitAttemptRequest) -> AttemptAnswer:
    return AttemptAnswer(
        label=body.answer.label,
        sequence=tuple(body.answer.sequence) if body.answer.sequence else None,
        pairs=body.answer.pairs,
        text=body.answer.text,
    )


@router.post(
    "/api/v1/documents/{document_id}/questions",
    response_model=QuestionView,
    status_code=status.HTTP_201_CREATED,
    summary="Create an assessment question",
)
def create_question(
    document_id: str, body: CreateQuestionRequest, context: WriterDep, request: Request
) -> QuestionView:
    """Curator act over owned evidence; `reviewed` quality is explicit, never implied."""
    try:
        question = _service(request).create_question(
            actor=context.actor,
            document_id=document_id,
            kind=body.kind,
            prompt=body.prompt,
            version=body.version,
            evidence=EvidenceAnchor(
                node_stable_id=body.evidence.node_stable_id,
                span_start=body.evidence.span_start,
                span_end=body.evidence.span_end,
            ),
            choices=tuple(body.choices),
            answer=AnswerKey(
                label=body.answer.label,
                sequence=tuple(body.answer.sequence) if body.answer.sequence else None,
                pairs=body.answer.pairs,
                accepted=tuple(body.answer.accepted) if body.answer.accepted else None,
            ),
            quality=body.quality,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidQuestion as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _question_view(question)


@router.get(
    "/api/v1/documents/{document_id}/questions",
    response_model=list[QuestionView],
    summary="List servable questions",
)
def list_servable(document_id: str, version: int, context: ActorDep, request: Request) -> list[QuestionView]:
    """Reviewed questions whose evidence matches the version; drafts and stale questions stay out."""
    try:
        questions = _service(request).list_servable(
            actor=context.actor,
            document_id=document_id,
            version=version,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidQuestion as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return [_question_view(question) for question in questions]


@router.get(
    "/api/v1/documents/{document_id}/questions/drafts",
    response_model=list[QuestionView],
    summary="List draft and retired questions",
)
def list_drafts(document_id: str, context: ActorDep, request: Request) -> list[QuestionView]:
    """The owner's rehearsal and curation view; these never count as reliable evidence."""
    try:
        questions = _service(request).list_drafts(
            actor=context.actor, document_id=document_id, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidQuestion as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return [_question_view(question) for question in questions]


@router.post(
    "/api/v1/documents/{document_id}/questions/{question_id}/attempts",
    response_model=AttemptView,
    status_code=status.HTTP_201_CREATED,
    summary="Submit an answer and receive the deterministic score",
)
def submit_attempt(
    document_id: str, question_id: str, body: SubmitAttemptRequest, context: WriterDep, request: Request
) -> AttemptView:
    """Server-side scoring only; unsupported open answers are refused, never approximated."""
    try:
        attempt = _service(request).submit_attempt(
            actor=context.actor,
            document_id=document_id,
            question_id=question_id,
            answer=_attempt_answer(body),
            confidence=body.confidence,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except UnsupportedScoring as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    except (InvalidQuestion, InvalidAttempt) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _attempt_view(attempt)


@router.get(
    "/api/v1/documents/{document_id}/questions/attempts",
    response_model=list[AttemptView],
    summary="List the owner's attempts",
)
def list_attempts(document_id: str, context: ActorDep, request: Request) -> list[AttemptView]:
    """The attempt history, including appealed attempts with their exclusion status visible."""
    try:
        attempts = _service(request).list_attempts(
            actor=context.actor, document_id=document_id, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidQuestion as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return [_attempt_view(attempt) for attempt in attempts]


@router.post(
    "/api/v1/documents/{document_id}/questions/attempts/{attempt_id}/appeal",
    response_model=AttemptView,
    summary="Appeal an attempt",
)
def appeal_attempt(
    document_id: str, attempt_id: str, body: AppealRequest, context: WriterDep, request: Request
) -> AttemptView:
    """One appeal per attempt; the score stands, reliable aggregates exclude the row."""
    try:
        attempt = _service(request).appeal_attempt(
            actor=context.actor,
            document_id=document_id,
            attempt_id=attempt_id,
            reason=body.reason,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except (InvalidQuestion, InvalidAttempt) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _attempt_view(attempt)
