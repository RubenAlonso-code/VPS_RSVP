"""ENRICH_DOCUMENT job and worker decision tests (F7-03, ADR 0040 D6, S7).

The job rides the existing queue and worker pattern (one queue per job type): the worker claims,
resolves the document's canonical nodes and chunks, runs the enrichment service — whose gateway
policy short-circuit decides first — and persists or refuses honestly. Enrichment is additive by
design: the worker imports no document-state service and the reader surfaces never import the
enrichment modules, both pinned structurally.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.domain.jobs import JobType

API_APP = Path(__file__).parent.parent / "app"


def test_job_type_has_the_enrich_document_member() -> None:
    assert JobType.ENRICH_DOCUMENT == "enrich_document"


def test_the_worker_declares_its_own_queue() -> None:
    from app.workers.enrich import TASK_NAME, TASK_QUEUE

    assert TASK_NAME == "app.workers.enrich.process"
    assert TASK_QUEUE == "jobs.enrich"


def test_the_worker_runs_the_service_and_persists_the_artifact() -> None:
    from app.adapters.memory.enrichment import InMemoryEnrichmentArtifactRepository
    from app.workers.enrich import run

    repository = InMemoryEnrichmentArtifactRepository()
    valid = json.dumps(
        {
            "summary": {
                "text": "La práctica deliberada sostiene la lectura.",
                "citations": [{"node_stable_id": "node-1", "token_start": 0, "token_end": 3}],
            },
            "concepts": [],
            "vocabulary": [],
            "questions": [],
        }
    )
    outcome = run(
        document_id="doc-1",
        content_version=1,
        nodes={"node-1": "La lectura rápida requiere práctica deliberada."},
        chunks=["La lectura rápida requiere práctica deliberada."],
        language="es",
        consent=True,
        repository=repository,
        gateway=_ScriptedGateway([valid]),
    )
    assert outcome == "saved"
    artifact = repository.latest("doc-1", content_version=1)
    assert artifact is not None and artifact.items


def test_a_policy_denial_refuses_without_persisting() -> None:
    from app.adapters.memory.enrichment import InMemoryEnrichmentArtifactRepository
    from app.domain.ai import PolicyDenied
    from app.workers.enrich import run

    repository = InMemoryEnrichmentArtifactRepository()
    outcome = run(
        document_id="doc-1",
        content_version=1,
        nodes={},
        chunks=[],
        language="es",
        consent=False,
        repository=repository,
        gateway=_ScriptedGateway([PolicyDenied(reason="mode-disabled")]),
    )
    assert outcome == "refused"
    assert repository.latest("doc-1", content_version=1) is None


def test_reading_surfaces_never_import_enrichment_modules() -> None:
    """The readers' backend surfaces stay structurally independent of enrichment (S7)."""
    reader_surfaces = [
        API_APP / "application" / "reading.py",
        API_APP / "api" / "content.py",
    ]
    for surface in reader_surfaces:
        source = surface.read_text()
        assert "app.domain.enrichment" not in source, surface
        assert "application.enrichment" not in source, surface


def test_the_enrich_worker_never_touches_document_state() -> None:
    """Enrichment is additive: it never mutates ingestion or reading readiness (S7)."""
    source = (API_APP / "workers" / "enrich.py").read_text()
    assert "app.application.reading" not in source
    assert "app.application.ingestion" not in source
    assert "ready" not in source.replace("already", "")


class _ScriptedGateway:
    """Minimal gateway double: records nothing, returns canned texts or raises."""

    def __init__(self, responses: list) -> None:
        self._responses = list(responses)

    def generate(self, request):
        from app.domain.ai import GatewayMode, ModelCallMetadata, ModelResponse

        outcome = self._responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return ModelResponse(
            text=outcome,
            metadata=ModelCallMetadata(
                purpose=request.purpose,
                mode=GatewayMode.DISABLED,
                adapter="fake",
                model_version="fake-enrich-1",
                prompt_version=request.prompt_version,
                schema_version=request.schema_version,
                usage=None,
                latency_ms=1,
            ),
        )
