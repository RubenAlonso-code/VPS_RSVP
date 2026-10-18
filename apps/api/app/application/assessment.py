"""The assessment service (F5-02, ADR 0029): curated questions, deterministic scoring, appeals.

Ownership follows the per-document rule (ADR 0011): only the document owner creates questions or
submits attempts, and every denial is audited. The service records the question's quality and the
scoring rules at score time, serves only reviewed questions whose version matches the requested
canonical version, and refuses to score open answers without a rubric.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.application.ports import AssessmentRepository, AuditLog, DocumentRepository
from app.domain.assessment import (
    MAX_APPEAL_LENGTH,
    AnswerKey,
    AssessmentAttempt,
    AssessmentQuestion,
    AttemptAnswer,
    AttemptStatus,
    EvidenceAnchor,
    InvalidAttempt,
    InvalidQuestion,
    QuestionKind,
    QuestionQuality,
    score_attempt,
)
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied


def _now() -> datetime:
    return datetime.now(UTC)


class AssessmentService:
    """Application boundary for the question bank and attempt lifecycle."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        assessments: AssessmentRepository,
        audit: AuditLog,
    ) -> None:
        self._documents = documents
        self._assessments = assessments
        self._audit = audit

    def _deny(self, actor: Actor, action: str, resource_id: str, request_id: str | None) -> None:
        self._audit.record(
            action=action,
            outcome="denied",
            reason="document is absent or not owned by the actor",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=resource_id,
        )
        raise AuthorizationDenied()

    def _owned_document(self, actor: Actor, document_id: str, request_id: str | None, action: str) -> None:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._deny(actor, action, document_id, request_id)

    # --- questions --------------------------------------------------------------------------------

    def create_question(
        self,
        *,
        actor: Actor,
        document_id: str,
        kind: str,
        prompt: str,
        version: int,
        evidence: EvidenceAnchor,
        choices: tuple[str, ...] | list[str],
        answer: AnswerKey,
        quality: str,
        request_id: str | None = None,
    ) -> AssessmentQuestion:
        """Create one question over owned evidence; `reviewed` is an explicit curator act."""
        self._owned_document(actor, document_id, request_id, "assess")
        try:
            question_kind = QuestionKind(kind)
            question_quality = QuestionQuality(quality)
        except ValueError as exc:
            raise InvalidQuestion(f"unknown kind or quality: {exc.args[0]!r}") from exc
        if not evidence.node_stable_id or evidence.span_start >= evidence.span_end:
            raise InvalidQuestion("evidence must anchor a non-empty span of one node")
        if not 1 <= len(prompt) <= 500:
            raise InvalidQuestion("prompt must be 1..500 characters")
        pool = tuple(choices)
        _validate_answer_shape(question_kind, pool, answer)
        question = AssessmentQuestion(
            question_id=str(uuid.uuid4()),
            tenant_id=actor.tenant_id,
            document_id=document_id,
            owner_user_id=actor.user_id,
            version=version,
            kind=question_kind,
            prompt=prompt,
            choices=pool,
            answer=answer,
            evidence=evidence,
            quality=question_quality,
            created_at=_now(),
        )
        self._assessments.save_question(question)
        return question

    def list_servable(
        self, *, actor: Actor, document_id: str, version: int, request_id: str | None = None
    ) -> list[AssessmentQuestion]:
        """Reviewed questions whose evidence matches the requested canonical version — nothing else.

        Drafts, retired questions, and stale-version questions never silently join this list (the
        mechanical enforcement of "low-quality questions do not count as reliable evidence").
        """
        self._owned_document(actor, document_id, request_id, "assess")
        return [
            question
            for question in self._assessments.questions_for_document(document_id)
            if question.quality == QuestionQuality.REVIEWED and question.version == version
        ]

    def list_drafts(self, *, actor: Actor, document_id: str, request_id: str | None = None) -> list[AssessmentQuestion]:
        """The owner's draft and retired questions, for rehearsal and curation."""
        self._owned_document(actor, document_id, request_id, "assess")
        return [
            question
            for question in self._assessments.questions_for_document(document_id)
            if question.quality in (QuestionQuality.DRAFT, QuestionQuality.RETIRED)
        ]

    # --- attempts ---------------------------------------------------------------------------------

    def submit_attempt(
        self,
        *,
        actor: Actor,
        document_id: str,
        question_id: str,
        answer: AttemptAnswer,
        confidence: int | None = None,
        request_id: str | None = None,
    ) -> AssessmentAttempt:
        """Score one answer with the question's deterministic rubric; the client never self-reports."""
        self._owned_document(actor, document_id, request_id, "assess")
        question = self._assessments.get_question(question_id)
        if question is None or question.tenant_id != actor.tenant_id or question.document_id != document_id:
            raise InvalidQuestion(f"question {question_id} does not exist in this document")
        score = score_attempt(question, answer)
        attempt = AssessmentAttempt(
            attempt_id=str(uuid.uuid4()),
            tenant_id=actor.tenant_id,
            document_id=document_id,
            user_id=actor.user_id,
            question_id=question_id,
            question_version=question.version,
            answer=answer,
            confidence=confidence,
            correct=score.correct,
            scoring_version=score.scoring_version,
            question_quality=score.question_quality,
            created_at=_now(),
        )
        self._assessments.save_attempt(attempt)
        return attempt

    def list_attempts(
        self, *, actor: Actor, document_id: str, request_id: str | None = None
    ) -> list[AssessmentAttempt]:
        """The owner's attempt history for one document."""
        self._owned_document(actor, document_id, request_id, "assess")
        return self._assessments.attempts_for_document(document_id, actor.user_id)

    def appeal_attempt(
        self,
        *,
        actor: Actor,
        document_id: str,
        attempt_id: str,
        reason: str,
        request_id: str | None = None,
    ) -> AssessmentAttempt:
        """Mark an attempt appealed: the score stands, but the attempt leaves reliable evidence."""
        self._owned_document(actor, document_id, request_id, "assess")
        attempt = self._assessments.get_attempt(attempt_id)
        if (
            attempt is None
            or attempt.tenant_id != actor.tenant_id
            or attempt.document_id != document_id
            or attempt.user_id != actor.user_id
        ):
            raise InvalidAttempt(f"attempt {attempt_id} does not exist for this user")
        if attempt.status == AttemptStatus.APPEALED:
            raise InvalidAttempt(f"attempt {attempt_id} is already appealed")
        if not 1 <= len(reason) <= MAX_APPEAL_LENGTH:
            raise InvalidAttempt(f"appeal reason must be 1..{MAX_APPEAL_LENGTH} characters")
        appealed = attempt.model_copy(update={"status": AttemptStatus.APPEALED, "appeal_reason": reason})
        self._assessments.save_attempt(appealed)
        return appealed


def _validate_answer_shape(kind: QuestionKind, pool: tuple[str, ...], answer: AnswerKey) -> None:
    """Each kind carries exactly its rubric shape, anchored in the question's own choices."""
    if kind == QuestionKind.MULTIPLE_CHOICE:
        if not answer.label or answer.label not in pool:
            raise InvalidQuestion("multiple_choice needs an answer label present in choices")
        if answer.sequence or answer.pairs or answer.accepted:
            raise InvalidQuestion("multiple_choice rubric carries only a label")
    elif kind == QuestionKind.ORDERING:
        if not answer.sequence or not set(answer.sequence) <= set(pool):
            raise InvalidQuestion("ordering needs a sequence drawn from choices")
        if answer.label or answer.pairs or answer.accepted:
            raise InvalidQuestion("ordering rubric carries only a sequence")
    elif kind == QuestionKind.MATCHING:
        if not answer.pairs or not set(answer.pairs) <= set(pool):
            raise InvalidQuestion("matching needs pairs whose keys are drawn from choices")
        if answer.label or answer.sequence or answer.accepted:
            raise InvalidQuestion("matching rubric carries only pairs")
    else:
        if answer.label or answer.sequence or answer.pairs:
            raise InvalidQuestion("short_answer rubric carries only accepted answers")
        if answer.accepted is not None and not answer.accepted:
            raise InvalidQuestion("short_answer accepted answers must be non-empty when present")
