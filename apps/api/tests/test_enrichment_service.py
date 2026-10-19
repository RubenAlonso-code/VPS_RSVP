"""Enrichment service decision tests (F7-03, ADR 0040 D4/D6, S1/S5/S6).

The service is the only orchestrator: it builds the prompt, goes through the gateway (whose
policy short-circuit decides before any generation), parses the model's output as data only,
verifies every item's citations, assigns states with the guarded machine, and regenerates by
superseding — never overwriting. The gateway here is a scripted fake, the repository in-memory.
"""

from __future__ import annotations

import json

from app.adapters.memory.enrichment import InMemoryEnrichmentArtifactRepository
from app.application.enrichment import EnrichmentService
from app.domain.ai import DocumentAiPolicy, GatewayMode, ModelCallMetadata, ModelResponse
from app.domain.enrichment import ENRICHMENT_SCHEMA_VERSION, PROMPT_VERSION, EnrichmentState

NODES = {
    "node-1": "La lectura rápida requiere práctica deliberada y mediciones honestas del progreso.",
    "node-2": "El modelo calcula features deterministas para cada versión del documento.",
}
CHUNKS = [NODES["node-1"]]
VALID_OUTPUT = json.dumps(
    {
        "summary": {
            "text": "La práctica deliberada sostiene la lectura rápida.",
            "citations": [{"node_stable_id": "node-1", "token_start": 0, "token_end": 3}],
        },
        "concepts": [
            {
                "term": "práctica deliberada",
                "explanation": "El motor del progreso medible.",
                "citations": [{"node_stable_id": "node-1", "token_start": 0, "token_end": 3}],
            }
        ],
        "vocabulary": [],
        "questions": [],
    }
)


class FakeGateway:
    """A scripted gateway: records requests, returns canned texts, raises on demand."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.requests: list[object] = []

    def generate(self, request):
        self.requests.append(request)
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


def _service(texts: list[str | Exception]) -> tuple[EnrichmentService, FakeGateway]:
    gateway = FakeGateway(texts)
    return (
        EnrichmentService(gateway=gateway, artifacts=InMemoryEnrichmentArtifactRepository()),
        gateway,
    )


def _run(service: EnrichmentService, **overrides):
    return service.run_enrichment(
        document_id="doc-1",
        content_version=1,
        nodes=NODES,
        chunks=CHUNKS,
        language="es",
        consent=True,
        document_policy=DocumentAiPolicy.ALLOWED,
        **overrides,
    )


def test_a_valid_run_validates_grounded_items_and_pins_the_request_shape() -> None:
    service, gateway = _service([VALID_OUTPUT])
    result = _run(service)
    assert result.status == "completed"
    assert result.artifact is not None
    states = {item.state for item in result.artifact.items}
    assert states == {EnrichmentState.VALIDATED}
    request = gateway.requests[0]
    assert request.purpose == "enrichment"
    assert request.prompt_version == PROMPT_VERSION
    assert request.schema_version == ENRICHMENT_SCHEMA_VERSION
    assert request.document_id == "doc-1"
    assert "práctica deliberada" in request.prompt


def test_a_policy_denial_refuses_without_creating_an_artifact() -> None:
    from app.domain.ai import PolicyDenied

    service, gateway = _service([PolicyDenied(reason="mode-disabled")])
    result = _run(service)
    assert result.status == "refused"
    assert result.artifact is None
    assert gateway.requests and gateway.requests[0].prompt  # the request was built, then denied
    assert service.artifacts.latest("doc-1", content_version=1) is None


def test_invalid_schema_output_persists_an_honest_failed_draft() -> None:
    service, _gateway = _service(["this is not json"])
    result = _run(service)
    assert result.status == "completed"
    assert result.artifact is not None
    assert result.artifact.parse_error is not None
    assert result.artifact.items == ()


def test_a_missing_citation_rejects_that_item_and_validates_the_rest() -> None:
    bad = json.dumps(
        {
            "summary": {
                "text": "Resumen sin sustento real.",
                "citations": [{"node_stable_id": "missing", "token_start": 0, "token_end": 1}],
            },
            "concepts": [
                {
                    "term": "práctica deliberada",
                    "explanation": "El motor del progreso.",
                    "citations": [{"node_stable_id": "node-1", "token_start": 0, "token_end": 3}],
                }
            ],
            "vocabulary": [],
            "questions": [],
        }
    )
    service, _gateway = _service([bad])
    result = _run(service)
    assert result.artifact is not None
    by_state: dict[EnrichmentState, int] = {}
    for item in result.artifact.items:
        by_state[item.state] = by_state.get(item.state, 0) + 1
    assert by_state == {EnrichmentState.REJECTED: 1, EnrichmentState.VALIDATED: 1}
    rejected = [item for item in result.artifact.items if item.state is EnrichmentState.REJECTED]
    assert "missing" in (rejected[0].reason or "")


def test_regeneration_supersedes_and_never_overwrites() -> None:
    service, _gateway = _service([VALID_OUTPUT, VALID_OUTPUT])
    first = _run(service)
    second = _run(service)
    assert first.artifact is not None and second.artifact is not None
    assert first.artifact.ordinal == 1 and second.artifact.ordinal == 2
    assert first.artifact.superseded is False  # the returned handle is immutable; the store tracks it
    latest = service.artifacts.latest("doc-1", content_version=1)
    assert latest is not None and latest.ordinal == 2
    runs = service.artifacts.list_runs("doc-1", content_version=1)
    assert len(runs) == 2 and runs[0].superseded is True and runs[1].superseded is False


def test_no_chain_of_thought_ever_reaches_the_artifact() -> None:
    with_cot = json.dumps(
        {
            "summary": {
                "text": "La práctica deliberada sostiene la lectura.",
                "citations": [{"node_stable_id": "node-1", "token_start": 0, "token_end": 3}],
            },
            "concepts": [],
            "vocabulary": [],
            "questions": [],
            "reasoning": "Step 1: think secretly. Step 2: never show this.",
        }
    )
    service, _gateway = _service([with_cot])
    result = _run(service)
    assert result.artifact is not None
    blob = json.dumps(result.artifact, default=lambda o: o.__dict__, ensure_ascii=False)
    assert "reasoning" not in blob
    assert "think secretly" not in blob
