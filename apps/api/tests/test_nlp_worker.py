"""NLP_FEATURES job and worker decision tests (F7-02, ADR 0039 D5, S5/S6).

The job rides the existing queue and worker pattern; the worker persists one artifact per
document version. Reprocessing with the pinned model is byte-reproducible. Reading readiness is
structurally isolated: the reader-facing surfaces never import the NLP modules, and the NLP
worker never touches ingestion or document state.
"""

from __future__ import annotations

from pathlib import Path

from app.adapters.memory.nlp import InMemoryNlpArtifactRepository
from app.domain.jobs import JobType

API_APP = Path(__file__).parent.parent / "app"


def test_job_type_has_the_nlp_features_member() -> None:
    assert JobType.NLP_FEATURES == "nlp_features"


def test_the_worker_declares_its_own_queue() -> None:
    from app.workers.nlp_features import TASK_NAME, TASK_QUEUE

    assert TASK_NAME == "app.workers.nlp_features.process"
    assert TASK_QUEUE == "jobs.nlp"


def test_the_worker_persists_one_artifact_per_document_version() -> None:
    from app.workers.nlp_features import run

    repository = InMemoryNlpArtifactRepository()
    outcome = run(
        document_id="doc-1",
        content_version=3,
        text="Hola mundo. ¿Cómo estás?",
        language="es",
        repository=repository,
    )
    assert outcome == "saved"
    artifact = repository.latest("doc-1", content_version=3)
    assert artifact is not None
    assert artifact["word_count"] == 4


def test_reprocessing_with_the_pinned_model_is_byte_reproducible() -> None:
    from app.workers.nlp_features import run

    first, second = InMemoryNlpArtifactRepository(), InMemoryNlpArtifactRepository()
    for repository in (first, second):
        run(
            document_id="doc-1",
            content_version=1,
            text="Naciones Unidas publicó un informe. La dificultad es una estimación.",
            language="es",
            repository=repository,
        )
    assert first.latest("doc-1", content_version=1) == second.latest("doc-1", content_version=1)


def test_an_unknown_pinned_version_refuses_to_persist() -> None:
    from app.workers.nlp_features import run

    repository = InMemoryNlpArtifactRepository()
    outcome = run(
        document_id="doc-1",
        content_version=1,
        text="Hola mundo.",
        language="es",
        repository=repository,
        model_version="nlp-0.0.0-nonexistent",
    )
    assert outcome == "refused"
    assert repository.latest("doc-1", content_version=1) is None


def test_reading_surfaces_never_import_nlp_modules() -> None:
    """The readers' backend surfaces stay structurally independent of the NLP pipeline (S6)."""
    reader_surfaces = [
        API_APP / "application" / "reading.py",
        API_APP / "api" / "content.py",
        API_APP / "application" / "insights.py",
        API_APP / "api" / "insights.py",
    ]
    for surface in reader_surfaces:
        source = surface.read_text()
        assert "app.domain.nlp" not in source, surface
        assert "adapters.memory.nlp" not in source, surface


def test_the_nlp_worker_never_touches_document_state() -> None:
    """Feature extraction is additive: it never mutates ingestion or reading readiness (S6)."""
    source = (API_APP / "workers" / "nlp_features.py").read_text()
    assert "app.application.reading" not in source
    assert "app.application.ingestion" not in source
    assert "ready" not in source.replace("already", "")
