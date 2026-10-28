"""The insights API (F5-04, ADR 0031): dictionary and owner-scoped derived snapshots.

The domain suite pins the derivation rules; this suite pins the contract: the served dictionary,
owner-scoped document insights with honest missing data, and the per-user overview roll-up.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.adapters.memory.assessment import InMemoryAssessmentRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.insights import InsightsService
from app.domain.assessment import (
    ASSESSMENT_SCORING_VERSION,
    AssessmentAttempt,
    AttemptAnswer,
    AttemptStatus,
    QuestionQuality,
)
from app.domain.reading import ReadingEvent, ReadingEventType, ReadingMode, ReadingSession
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness

DOC_1 = "550e8400-e29b-41d4-a716-446655440000"
DOC_2 = "550e8400-e29b-41d4-a716-446655440001"
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


@dataclass
class InsightsApiHarness:
    """The app with an injected insights service over in-memory stores."""

    http: TestClient
    documents: InMemoryDocumentRepository
    reading: InMemoryReadingRepository
    assessments: InMemoryAssessmentRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]
    tenant_id: str
    user_id: str


class StubCanonical:
    """A minimal canonical store: the language dimension is its only observable effect."""

    def __init__(self, language: str) -> None:
        self._language = language

    def save_version(self, *args: object, **kwargs: object) -> None: ...

    def get_version(self, document_id: str, version: int) -> object:
        return SimpleNamespace(document=SimpleNamespace(language=self._language))

    def get_version_by_id(self, document_id: str, version_id: str) -> None:
        return None


def build_api(canonical: object | None = None, *, add_documents: bool = True) -> InsightsApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    reading = InMemoryReadingRepository()
    assessments = InMemoryAssessmentRepository()
    app = create_app(
        identity_service=identity.service,
        insights_service=InsightsService(
            documents=documents,
            reading=reading,
            assessments=assessments,
            canonical=canonical,
            audit=RecordingAuditLog(),
        ),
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
    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    me = http.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session.token}"}).json()
    if add_documents:
        for document_id, title in [(DOC_1, "First"), (DOC_2, "Second")]:
            documents.add(
                Document(
                    id=document_id,
                    tenant_id=me["tenant_id"],
                    owner_user_id=me["user_id"],
                    title=title,
                    created_at=NOW,
                )
            )
    return InsightsApiHarness(
        http=http,
        documents=documents,
        reading=reading,
        assessments=assessments,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
        tenant_id=me["tenant_id"],
        user_id=me["user_id"],
    )


@pytest.fixture()
def api() -> InsightsApiHarness:
    return build_api()


def _session(
    api: InsightsApiHarness,
    document_id: str,
    session_id: str,
    mode: str = "rsvp",
    device: str = "device-1",
) -> None:
    api.reading.register_session(
        ReadingSession(
            document_id=document_id,
            tenant_id=api.tenant_id,
            session_id=session_id,
            device_id=device,
            mode=ReadingMode(mode),
            created_at=NOW,
        )
    )


def _positions(
    api: InsightsApiHarness,
    document_id: str,
    session_id: str,
    tokens: list[int],
    device: str = "device-1",
) -> None:
    accepted, _, _ = api.reading.ingest_events(
        [
            ReadingEvent(
                document_id=document_id,
                tenant_id=api.tenant_id,
                session_id=session_id,
                device_id=device,
                event_id=f"{session_id}-{index}",
                seq=index + 1,
                type=ReadingEventType.POSITION_REPORT,
                occurred_at=NOW + timedelta(seconds=60 * index),
                payload={"token": token},
            )
            for index, token in enumerate(tokens)
        ],
        recorded_at=NOW,
    )
    assert len(accepted) == len(tokens)


class TestDictionary:
    def test_dictionary_is_served(self, api: InsightsApiHarness) -> None:
        response = api.http.get("/api/v1/insights/dictionary", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["computation_version"] == "insights-aggregates-v1"
        names = {spec["name"] for spec in body["metrics"]}
        assert {"tokens_per_minute", "comprehension_ratio", "active_minutes"} <= names
        tokens = next(spec for spec in body["metrics"] if spec["name"] == "tokens_per_minute")
        assert "words" in tokens["caveat"].lower()

    def test_dictionary_needs_authentication(self) -> None:
        anonymous = build_api().http.get("/api/v1/insights/dictionary")
        assert anonymous.status_code == 401


class TestDocumentInsights:
    def test_owner_sees_raw_measures(self, api: InsightsApiHarness) -> None:
        _session(api, DOC_1, "s1")
        _positions(api, DOC_1, "s1", [100, 400])  # 300 tok/min over one minute
        response = api.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["computation_version"] == "insights-aggregates-v1"
        assert body["session_count"] == 1
        assert body["metrics"]["tokens_per_minute"]["value"] == 300.0
        assert body["metrics"]["tokens_per_minute"]["insufficient_sample"] is True

    def test_stranger_and_absent_documents_are_denied(self, api: InsightsApiHarness) -> None:
        foreign = api.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=api.stranger_headers)
        assert foreign.status_code == 403
        assert foreign.json()["error"]["message"] == "forbidden"
        absent = api.http.get(
            "/api/v1/documents/99999999-9999-9999-9999-999999999999/insights",
            headers=api.headers,
        )
        assert absent.status_code == 403

    def test_missing_data_is_named_never_imputed(self, api: InsightsApiHarness) -> None:
        response = api.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        speed = body["metrics"]["tokens_per_minute"]
        assert speed["value"] is None and speed["sample_count"] == 0
        assert speed["insufficient_sample"] is True
        assert "tokens_per_minute" in body["missing"]

    def test_language_comes_from_canonical_when_wired(self) -> None:
        api = build_api(canonical=StubCanonical("en"))
        response = api.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=api.headers)
        assert response.json()["language"] == "en"
        plain = build_api()
        unlisted = plain.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=plain.headers)
        assert unlisted.json()["language"] is None  # honest absence without a canonical store


class TestOverview:
    def test_rollup_by_language_and_mode(self, api: InsightsApiHarness) -> None:
        _session(api, DOC_1, "s1", mode="rsvp")
        _positions(api, DOC_1, "s1", [100, 400])
        _session(api, DOC_2, "s2", mode="traditional", device="device-2")
        _positions(api, DOC_2, "s2", [100, 250], device="device-2")
        response = api.http.get("/api/v1/insights/overview", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["document_count"] == 2 and body["session_count"] == 2
        modes = {entry["mode"]: entry for entry in body["by_mode"]}
        assert modes["rsvp"]["tokens_per_minute"]["value"] == 300.0
        assert modes["traditional"]["tokens_per_minute"]["value"] == 150.0
        languages = body["by_language"]
        assert len(languages) == 1 and languages[0]["language"] is None

    def test_overview_is_empty_honestly(self) -> None:
        api = build_api(add_documents=False)
        response = api.http.get("/api/v1/insights/overview", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["document_count"] == 0
        assert set(body["missing"]) == {"tokens_per_minute", "comprehension_ratio", "active_minutes"}


class TestComprehensionSource:
    def test_attempts_feed_the_ratio_appeals_excluded(self, api: InsightsApiHarness) -> None:
        _session(api, DOC_1, "s1")
        for index, (correct, status) in enumerate([(True, "scored"), (False, "scored"), (True, "appealed")]):
            api.assessments.save_attempt(
                AssessmentAttempt(
                    attempt_id=f"attempt-{index}",
                    tenant_id=api.tenant_id,
                    document_id=DOC_1,
                    user_id=api.user_id,
                    question_id=f"question-{index}",
                    answer=AttemptAnswer(label="a"),
                    correct=correct,
                    scoring_version=ASSESSMENT_SCORING_VERSION,
                    question_quality=QuestionQuality.REVIEWED,
                    status=AttemptStatus(status),
                    created_at=NOW,
                )
            )
        response = api.http.get(f"/api/v1/documents/{DOC_1}/insights", headers=api.headers)
        ratio = response.json()["metrics"]["comprehension_ratio"]
        assert ratio["value"] == 0.5 and ratio["sample_count"] == 2
