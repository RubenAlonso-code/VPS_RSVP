"""The in-memory `AssessmentRepository` (F5-02): hermetic tests mirror the SQL semantics exactly.

Same uniqueness keys (question id PK, attempt id PK, per-document question lists, per-user attempt
lists) so a hermetic failure is a real contract failure, not fake-versus-SQL drift.
"""

from __future__ import annotations

from app.domain.assessment import AssessmentAttempt, AssessmentQuestion


class InMemoryAssessmentRepository:
    """The whole assessment store in dictionaries, ordered like the SQL implementation."""

    def __init__(self) -> None:
        self._questions: dict[str, AssessmentQuestion] = {}
        self._attempts: dict[str, AssessmentAttempt] = {}

    # --- questions --------------------------------------------------------------------------------

    def save_question(self, question: AssessmentQuestion) -> None:
        self._questions[question.question_id] = question

    def get_question(self, question_id: str) -> AssessmentQuestion | None:
        return self._questions.get(question_id)

    def questions_for_document(self, document_id: str) -> list[AssessmentQuestion]:
        return [question for question in self._questions.values() if question.document_id == document_id]

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        orphan_questions = [
            question_id
            for question_id, question in self._questions.items()
            if question.tenant_id == tenant_id and question.document_id == document_id
        ]
        for question_id in orphan_questions:
            del self._questions[question_id]
        attempts = [
            attempt_id
            for attempt_id, attempt in self._attempts.items()
            if attempt.tenant_id == tenant_id and attempt.document_id == document_id
        ]
        for attempt_id in attempts:
            del self._attempts[attempt_id]
        return len(orphan_questions) + len(attempts)

    # --- attempts ---------------------------------------------------------------------------------

    def save_attempt(self, attempt: AssessmentAttempt) -> None:
        self._attempts[attempt.attempt_id] = attempt

    def get_attempt(self, attempt_id: str) -> AssessmentAttempt | None:
        return self._attempts.get(attempt_id)

    def attempts_for_document(self, document_id: str, user_id: str) -> list[AssessmentAttempt]:
        return [
            attempt
            for attempt in self._attempts.values()
            if attempt.document_id == document_id and attempt.user_id == user_id
        ]
