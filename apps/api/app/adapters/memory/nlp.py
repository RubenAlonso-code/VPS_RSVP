"""The in-memory NLP feature-artifact repository (F7-02, ADR 0039 D4, S3/S4).

Artifacts are keyed by (document_id, content_version, model_version, schema_version): a changed
content or model version invalidates by key change — old keys keep serving their own artifact
and nothing is mutated in place, so a stale artifact can never be served as current. The stored
shape is the versioned JSON schema the extractor emits.
"""

from __future__ import annotations

from app.domain.nlp import NLP_MODEL_VERSION

SCHEMA_VERSION = "nlp-features-1"


class InMemoryNlpArtifactRepository:
    """Per-key artifact storage; `latest` is an honest None for unknown keys."""

    schema_version = SCHEMA_VERSION

    def __init__(self) -> None:
        self._artifacts: dict[tuple[str, int, str, str], dict[str, object]] = {}

    def _key(self, document_id: str, content_version: int) -> tuple[str, int, str, str]:
        return (document_id, content_version, NLP_MODEL_VERSION, SCHEMA_VERSION)

    def save(self, *, document_id: str, content_version: int, artifact: dict[str, object]) -> None:
        stamped = dict(artifact)
        stamped["schema_version"] = SCHEMA_VERSION
        stamped["model_version"] = NLP_MODEL_VERSION
        self._artifacts[self._key(document_id, content_version)] = stamped

    def latest(self, document_id: str, *, content_version: int) -> dict[str, object] | None:
        return self._artifacts.get(self._key(document_id, content_version))
