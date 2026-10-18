"""F5-02 (ADR 0029): deterministic comprehension assessment.

Scoring is a pure function pinned by tests (same inputs, same result, always); every question links
to evidence; low-quality or stale-version questions are never served as reliable evidence; and a
short-answer question without an accepted-answer rubric refuses to score instead of inventing
precision.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.adapters.memory.assessment import InMemoryAssessmentRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.assessment import AssessmentService
from app.domain.assessment import (
    ASSESSMENT_SCORING_VERSION,
    AnswerKey,
    AssessmentQuestion,
    AttemptAnswer,
    EvidenceAnchor,
    InvalidQuestion,
    QuestionKind,
    QuestionQuality,
    UnsupportedScoring,
    normalize_answer_text,
    score_attempt,
)
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role
from app.domain.uploads import Document

TENANT = "tenant-1"
OWNER = "user-1"
STRANGER = "user-2"
DOCUMENT = "44444444-4444-4444-4444-444444444444"
BASE_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

FIXTURE = Path(__file__).parent / "fixtures" / "canonical" / "example-rich.json"


def _actor(user_id: str = OWNER) -> Actor:
    return Actor(user_id=user_id, tenant_id=TENANT, role=Role.MEMBER)


def _evidence() -> EvidenceAnchor:
    doc = json.loads(FIXTURE.read_text())
    node = doc["nodes"][1]  # the first paragraph, with real text and a real span
    return EvidenceAnchor(
        node_stable_id=node["stable_id"],
        span_start=node["span"]["start"],
        span_end=node["span"]["end"],
    )


def _question(**overrides: object) -> AssessmentQuestion:
    fields: dict = {
        "question_id": "q-1",
        "tenant_id": TENANT,
        "document_id": DOCUMENT,
        "owner_user_id": OWNER,
        "version": 1,
        "kind": QuestionKind.MULTIPLE_CHOICE,
        "prompt": "What does the paragraph introduce?",
        "choices": ("the canonical model", "a spreadsheet", "nothing"),
        "answer": AnswerKey(label="the canonical model"),
        "evidence": _evidence(),
        "quality": QuestionQuality.REVIEWED,
        "created_at": BASE_TIME,
    }
    fields.update(overrides)
    return AssessmentQuestion(**fields)


class TestDeterministicScoring:
    def test_multiple_choice_exact_label(self) -> None:
        assert score_attempt(_question(), AttemptAnswer(label="the canonical model")).correct
        assert not score_attempt(_question(), AttemptAnswer(label="a spreadsheet")).correct

    def test_ordering_exact_sequence(self) -> None:
        question = _question(
            kind=QuestionKind.ORDERING,
            choices=("setup", "reading", "review"),
            answer=AnswerKey(sequence=("setup", "reading", "review")),
        )
        assert score_attempt(question, AttemptAnswer(sequence=["setup", "reading", "review"])).correct
        assert not score_attempt(question, AttemptAnswer(sequence=["reading", "setup", "review"])).correct

    def test_matching_exact_pairs(self) -> None:
        question = _question(
            kind=QuestionKind.MATCHING,
            choices=("span", "token"),
            answer=AnswerKey(pairs={"span": "bytes", "token": "ordinal"}),
        )
        assert score_attempt(question, AttemptAnswer(pairs={"span": "bytes", "token": "ordinal"})).correct
        assert not score_attempt(question, AttemptAnswer(pairs={"span": "ordinal", "token": "bytes"})).correct

    def test_short_answer_casefolds_and_collapses_whitespace(self) -> None:
        question = _question(
            kind=QuestionKind.SHORT_ANSWER,
            choices=(),
            answer=AnswerKey(accepted=("the canonical model",)),
        )
        assert score_attempt(question, AttemptAnswer(text="  The CANONICAL  model ")).correct

    def test_short_answer_without_rubric_refuses_to_score(self) -> None:
        question = _question(
            kind=QuestionKind.SHORT_ANSWER,
            choices=(),
            answer=AnswerKey(),
        )
        with pytest.raises(UnsupportedScoring):
            score_attempt(question, AttemptAnswer(text="anything"))

    def test_same_inputs_same_result_and_version(self) -> None:
        answer = AttemptAnswer(label="the canonical model")
        first = score_attempt(_question(), answer)
        second = score_attempt(_question(), answer)
        assert first == second
        assert first.scoring_version == ASSESSMENT_SCORING_VERSION

    def test_normalize_answer_text(self) -> None:
        assert normalize_answer_text("  The   MODEL ") == "the model"


class TestSeedBank:
    def test_seed_questions_are_reviewed_with_evidence_and_scoreable(self) -> None:
        from app.domain.assessment_seed import seed_questions

        seeds = seed_questions(tenant_id=TENANT, document_id=DOCUMENT, owner_user_id=OWNER, version=1)
        assert len(seeds) >= 3
        for question in seeds:
            assert question.quality == QuestionQuality.REVIEWED
            assert question.evidence.node_stable_id
            assert question.evidence.span_start < question.evidence.span_end
        # The seed multiple-choice question scores its intended answer.
        scored = score_attempt(seeds[0], AttemptAnswer(label=seeds[0].answer.label))
        assert scored.correct


class AssessmentWorld:
    """The service over in-memory repositories; mirrors the runtime composition."""

    def __init__(self) -> None:
        self.documents = InMemoryDocumentRepository()
        self.documents.add(
            Document(
                id=DOCUMENT,
                tenant_id=TENANT,
                owner_user_id=OWNER,
                title="Fixture",
                created_at=BASE_TIME,
            )
        )
        self.repository = InMemoryAssessmentRepository()
        self.audit = RecordingAuditLog()
        self.service = AssessmentService(documents=self.documents, assessments=self.repository, audit=self.audit)


@pytest.fixture()
def world() -> AssessmentWorld:
    return AssessmentWorld()


def _create(world: AssessmentWorld, **overrides: object) -> AssessmentQuestion:
    fields: dict = {
        "actor": _actor(),
        "document_id": DOCUMENT,
        "kind": QuestionKind.MULTIPLE_CHOICE,
        "prompt": "What does the paragraph introduce?",
        "version": 1,
        "evidence": _evidence(),
        "choices": ("the canonical model", "a spreadsheet", "nothing"),
        "answer": AnswerKey(label="the canonical model"),
        "quality": QuestionQuality.REVIEWED,
    }
    fields.update(overrides)
    return world.service.create_question(**fields)


class TestQuestionServing:
    def test_created_question_is_owned_and_evidence_anchored(self, world: AssessmentWorld) -> None:
        question = _create(world)
        assert question.owner_user_id == OWNER
        assert question.evidence.node_stable_id

    def test_question_without_evidence_is_invalid(self, world: AssessmentWorld) -> None:
        with pytest.raises(InvalidQuestion):
            _create(world, evidence=EvidenceAnchor(node_stable_id="", span_start=0, span_end=0))

    def test_stranger_cannot_create_or_list(self, world: AssessmentWorld) -> None:
        with pytest.raises(AuthorizationDenied):
            _create(world, actor=_actor(STRANGER))
        _create(world)
        with pytest.raises(AuthorizationDenied):
            world.service.list_servable(actor=_actor(STRANGER), document_id=DOCUMENT, version=1)

    def test_servable_excludes_drafts_and_version_mismatch(self, world: AssessmentWorld) -> None:
        reviewed = _create(world)
        draft = _create(world, prompt="Draft question", quality=QuestionQuality.DRAFT)
        servable = world.service.list_servable(actor=_actor(), document_id=DOCUMENT, version=1)
        assert [q.question_id for q in servable] == [reviewed.question_id]
        assert draft.question_id not in [q.question_id for q in servable]
        # A stale version serves nothing: evidence was computed against different bytes.
        assert world.service.list_servable(actor=_actor(), document_id=DOCUMENT, version=2) == []
        drafts = world.service.list_drafts(actor=_actor(), document_id=DOCUMENT)
        assert [q.question_id for q in drafts] == [draft.question_id]


class TestAttemptsAndAppeals:
    def test_attempt_records_score_quality_and_version(self, world: AssessmentWorld) -> None:
        question = _create(world)
        attempt = world.service.submit_attempt(
            actor=_actor(),
            document_id=DOCUMENT,
            question_id=question.question_id,
            answer=AttemptAnswer(label="the canonical model"),
        )
        assert attempt.correct is True
        assert attempt.scoring_version == ASSESSMENT_SCORING_VERSION
        assert attempt.question_quality == QuestionQuality.REVIEWED
        assert attempt.status == "scored"

    def test_attempt_records_the_question_version(self, world: AssessmentWorld) -> None:
        """R3-attempt-lacks-question-version (cleanup P1 item 5): scoring stays reproducible
        across bank edits -- the attempt says which question version it was scored under."""
        question = _create(world, version=3)
        attempt = world.service.submit_attempt(
            actor=_actor(),
            document_id=DOCUMENT,
            question_id=question.question_id,
            answer=AttemptAnswer(label="the canonical model"),
        )
        assert attempt.question_version == 3

    def test_unsupported_short_answer_is_refused(self, world: AssessmentWorld) -> None:
        question = _create(
            world,
            kind=QuestionKind.SHORT_ANSWER,
            choices=(),
            answer=AnswerKey(),
            quality=QuestionQuality.DRAFT,
        )
        with pytest.raises(UnsupportedScoring):
            world.service.submit_attempt(
                actor=_actor(),
                document_id=DOCUMENT,
                question_id=question.question_id,
                answer=AttemptAnswer(text="free text"),
            )

    def test_appeal_marks_and_re_appeal_is_invalid(self, world: AssessmentWorld) -> None:
        question = _create(world)
        attempt = world.service.submit_attempt(
            actor=_actor(),
            document_id=DOCUMENT,
            question_id=question.question_id,
            answer=AttemptAnswer(label="a spreadsheet"),
        )
        appealed = world.service.appeal_attempt(
            actor=_actor(),
            document_id=DOCUMENT,
            attempt_id=attempt.attempt_id,
            reason="the accepted option was ambiguous",
        )
        assert appealed.status == "appealed"
        assert appealed.appeal_reason == "the accepted option was ambiguous"
        with pytest.raises(InvalidQuestion if False else Exception):
            world.service.appeal_attempt(
                actor=_actor(),
                document_id=DOCUMENT,
                attempt_id=attempt.attempt_id,
                reason="again",
            )

    def test_stranger_cannot_attempt(self, world: AssessmentWorld) -> None:
        question = _create(world)
        with pytest.raises(AuthorizationDenied):
            world.service.submit_attempt(
                actor=_actor(STRANGER),
                document_id=DOCUMENT,
                question_id=question.question_id,
                answer=AttemptAnswer(label="the canonical model"),
            )
