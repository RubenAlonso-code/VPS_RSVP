"""The assessment API (F5-02, ADR 0029): the HTTP journey over the deterministic rubric.

The service-level suite (test_assessment.py) pins the domain rules; this suite pins the contract:
honest serving (drafts and stale versions excluded), server-side scoring, the fixed 403 envelope
for strangers, 422 for rubricless open answers, and the appeal marking.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from app.adapters.memory.assessment import InMemoryAssessmentRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.assessment import AssessmentService
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

DOCUMENT = "44444444-4444-4444-4444-444444444444"
FIXTURE = Path(__file__).parent / "fixtures" / "canonical" / "example-rich.json"


@dataclass
class AssessmentApiHarness:
    """The app with an injected assessment service, plus authenticated headers."""

    http: TestClient
    assessments: InMemoryAssessmentRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def build_api() -> AssessmentApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    assessments = InMemoryAssessmentRepository()
    app = create_app(
        identity_service=identity.service,
        assessment_service=AssessmentService(documents=documents, assessments=assessments, audit=RecordingAuditLog()),
    )
    http = TestClient(app)
    registered = http.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.invalid",
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert registered.status_code == 201, registered.text
    tenant_id = registered.json()["tenant_id"]
    user_id = registered.json()["user_id"]
    documents.add(
        Document(
            id=DOCUMENT,
            tenant_id=tenant_id,
            owner_user_id=user_id,
            title="Fixture",
            created_at=BASE_TIME,
        )
    )
    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    return AssessmentApiHarness(
        http=http,
        assessments=assessments,
        headers={"Authorization": f"Bearer {session.id}"},
        stranger_headers={"Authorization": f"Bearer {stranger.id}"},
    )


@pytest.fixture()
def api() -> AssessmentApiHarness:
    return build_api()


def _evidence() -> dict:
    node = json.loads(FIXTURE.read_text())["nodes"][1]
    return {
        "node_stable_id": node["stable_id"],
        "span_start": node["span"]["start"],
        "span_end": node["span"]["end"],
    }


def _create_question(api: AssessmentApiHarness, **overrides: object) -> dict:
    body: dict = {
        "kind": "multiple_choice",
        "prompt": "Which subject does the paragraph introduce?",
        "version": 1,
        "evidence": _evidence(),
        "choices": ["the canonical model", "a spreadsheet", "nothing"],
        "answer": {"label": "the canonical model"},
        "quality": "reviewed",
    }
    body.update(overrides)
    created = api.http.post(f"/api/v1/documents/{DOCUMENT}/questions", json=body, headers=api.headers)
    assert created.status_code == 201, created.text
    return created.json()


def _attempt(api: AssessmentApiHarness, question_id: str, label: str, **extra: object) -> TestClient.response:  # type: ignore[name-defined]
    return api.http.post(
        f"/api/v1/documents/{DOCUMENT}/questions/{question_id}/attempts",
        json={"answer": {"label": label}, **extra},
        headers=api.headers,
    )


class TestServing:
    def test_created_question_carries_evidence(self, api: AssessmentApiHarness) -> None:
        question = _create_question(api)
        assert question["evidence"]["node_stable_id"]
        assert question["quality"] == "reviewed"

    def test_servable_excludes_drafts_and_stale_versions(self, api: AssessmentApiHarness) -> None:
        reviewed = _create_question(api)
        _create_question(api, prompt="A draft", quality="draft")
        servable = api.http.get(f"/api/v1/documents/{DOCUMENT}/questions?version=1", headers=api.headers)
        assert servable.status_code == 200
        assert [q["question_id"] for q in servable.json()] == [reviewed["question_id"]]
        stale = api.http.get(f"/api/v1/documents/{DOCUMENT}/questions?version=2", headers=api.headers)
        assert stale.status_code == 200
        assert stale.json() == []
        drafts = api.http.get(f"/api/v1/documents/{DOCUMENT}/questions/drafts", headers=api.headers)
        assert drafts.status_code == 200
        assert len(drafts.json()) == 1

    def test_stranger_is_403(self, api: AssessmentApiHarness) -> None:
        _create_question(api)
        foreign = api.http.get(f"/api/v1/documents/{DOCUMENT}/questions?version=1", headers=api.stranger_headers)
        assert foreign.status_code == 403
        assert foreign.json()["error"]["message"] == "forbidden"


class TestAttempts:
    def test_attempt_is_scored_server_side(self, api: AssessmentApiHarness) -> None:
        question = _create_question(api)
        right = _attempt(api, question["question_id"], "the canonical model")
        assert right.status_code == 201
        assert right.json()["correct"] is True
        assert right.json()["scoring_version"] == "assessment-scoring-v1"
        wrong = _attempt(api, question["question_id"], "a spreadsheet")
        assert wrong.json()["correct"] is False

    def test_rubricless_open_answer_is_422(self, api: AssessmentApiHarness) -> None:
        question = _create_question(
            api,
            kind="short_answer",
            choices=[],
            answer={},
            quality="draft",
            prompt="Explain the model.",
        )
        refused = api.http.post(
            f"/api/v1/documents/{DOCUMENT}/questions/{question['question_id']}/attempts",
            json={"answer": {"text": "free form thoughts"}},
            headers=api.headers,
        )
        assert refused.status_code == 422

    def test_appeal_marks_and_re_appeal_is_422(self, api: AssessmentApiHarness) -> None:
        question = _create_question(api)
        wrong = _attempt(api, question["question_id"], "a spreadsheet").json()
        appealed = api.http.post(
            f"/api/v1/documents/{DOCUMENT}/questions/attempts/{wrong['attempt_id']}/appeal",
            json={"reason": "the accepted option was ambiguous"},
            headers=api.headers,
        )
        assert appealed.status_code == 200
        body = appealed.json()
        assert body["status"] == "appealed"
        assert body["appeal_reason"] == "the accepted option was ambiguous"
        assert body["correct"] is False  # the score stands; reliability is what changes
        again = api.http.post(
            f"/api/v1/documents/{DOCUMENT}/questions/attempts/{wrong['attempt_id']}/appeal",
            json={"reason": "again"},
            headers=api.headers,
        )
        assert again.status_code == 422

    def test_stranger_cannot_attempt(self, api: AssessmentApiHarness) -> None:
        question = _create_question(api)
        foreign = api.http.post(
            f"/api/v1/documents/{DOCUMENT}/questions/{question['question_id']}/attempts",
            json={"answer": {"label": "the canonical model"}},
            headers=api.stranger_headers,
        )
        assert foreign.status_code == 403
