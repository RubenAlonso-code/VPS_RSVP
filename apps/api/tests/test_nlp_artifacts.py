"""Feature-artifact repository decision tests (F7-02, ADR 0039 D4, S3/S4).

Artifacts are keyed by (document_id, content_version, model_version, schema_version); a key
change invalidates by replacement — nothing is mutated in place, so a stale artifact can never
be served as current. The repository stores the versioned JSON schema shape.
"""

from __future__ import annotations

from app.adapters.memory.nlp import InMemoryNlpArtifactRepository
from app.domain.nlp import NLP_MODEL_VERSION, extract_features, features_to_json

FEATURES = extract_features("Hola mundo. ¿Cómo estás?", "es")


def _save(repo: InMemoryNlpArtifactRepository, content_version: int = 1) -> None:
    repo.save(
        document_id="doc-1",
        content_version=content_version,
        artifact=features_to_json(FEATURES),
    )


def test_a_saved_artifact_is_returned_for_its_exact_key() -> None:
    repo = InMemoryNlpArtifactRepository()
    _save(repo)
    artifact = repo.latest("doc-1", content_version=1)
    assert artifact is not None
    assert artifact["model_version"] == NLP_MODEL_VERSION
    assert artifact["word_count"] == 4


def test_a_new_content_version_invalidates_by_replacement_not_mutation() -> None:
    repo = InMemoryNlpArtifactRepository()
    _save(repo, content_version=1)
    _save(repo, content_version=2)
    # The old key still serves the old artifact: invalidation is by key, never in place.
    assert repo.latest("doc-1", content_version=1)["word_count"] == 4
    assert repo.latest("doc-1", content_version=2)["word_count"] == 4
    assert repo.latest("doc-1", content_version=2) is not repo.latest("doc-1", content_version=1)


def test_latest_returns_none_for_unknown_documents_or_versions() -> None:
    repo = InMemoryNlpArtifactRepository()
    _save(repo)
    assert repo.latest("missing", content_version=1) is None
    assert repo.latest("doc-1", content_version=9) is None


def test_the_repository_tracks_schema_version_explicitly() -> None:
    repo = InMemoryNlpArtifactRepository()
    _save(repo)
    assert repo.schema_version == "nlp-features-1"
    artifact = repo.latest("doc-1", content_version=1)
    assert artifact is not None
    assert artifact["schema_version"] == "nlp-features-1"


def test_missing_artifacts_are_an_honest_none_not_an_error() -> None:
    repo = InMemoryNlpArtifactRepository()
    assert repo.latest("doc-1", content_version=1) is None
