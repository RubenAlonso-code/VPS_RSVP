"""The enrichment service: the only orchestrator of a grounded run (F7-03, ADR 0040).

One run: build the prompt (immutable, minimal context), go through the gateway — whose policy
short-circuit decides before any generation (D6) — parse the model's output as data only (D5),
verify every item's citations mechanically (D1/D2), assign states through the guarded machine
(D3), and persist a new artifact that supersedes the previous run without overwriting it (D4).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.memory.enrichment import InMemoryEnrichmentArtifactRepository
from app.adapters.model_gateway import ModelGatewayService
from app.domain.ai import DocumentAiPolicy, GenerationRequest, PolicyDenied
from app.domain.enrichment import (
    ENRICHMENT_SCHEMA_VERSION,
    PROMPT_VERSION,
    EnrichmentArtifact,
    assign_state,
    build_enrichment_prompt,
    parse_enrichment_output,
    verify_citations,
)


@dataclass(frozen=True)
class EnrichmentRunResult:
    """One run's outcome: a persisted artifact, or an honest typed refusal (D6)."""

    status: str
    artifact: EnrichmentArtifact | None
    reason: str | None = None


class EnrichmentService:
    """Compose a gateway (any ModelGateway implementation) with an artifact repository."""

    def __init__(self, gateway: ModelGatewayService, artifacts: InMemoryEnrichmentArtifactRepository) -> None:
        self._gateway = gateway
        self.artifacts = artifacts

    def run_enrichment(
        self,
        *,
        document_id: str,
        content_version: int,
        nodes: dict[str, str],
        chunks: list[str],
        language: str | None,
        consent: bool,
        document_policy: DocumentAiPolicy,
    ) -> EnrichmentRunResult:
        prompt = build_enrichment_prompt(chunks=chunks, language=language)
        request = GenerationRequest(
            purpose="enrichment",
            prompt=prompt,
            consent=consent,
            document_policy=document_policy,
            document_id=document_id,
            prompt_version=PROMPT_VERSION,
            schema_version=ENRICHMENT_SCHEMA_VERSION,
        )
        try:
            response = self._gateway.generate(request)
        except PolicyDenied as denied:
            return EnrichmentRunResult(status="refused", artifact=None, reason=denied.reason)

        items, parse_error = parse_enrichment_output(response.text)
        verified = [
            assign_state(
                item,
                verified=check.ok,
                reason=check.reason,
            )
            for item, check in (
                (item, verify_citations(claim=item.text, citations=list(item.citations), nodes=nodes)) for item in items
            )
        ]

        previous = self.artifacts.latest(document_id, content_version=content_version)
        if previous is not None:
            self.artifacts.supersede(document_id, content_version=content_version, ordinal=previous.ordinal)
        artifact = EnrichmentArtifact(
            document_id=document_id,
            content_version=content_version,
            model_version=response.metadata.model_version,
            schema_version=ENRICHMENT_SCHEMA_VERSION,
            ordinal=(previous.ordinal + 1) if previous is not None else 1,
            items=tuple(verified),
            parse_error=parse_error,
        )
        self.artifacts.save(artifact)
        return EnrichmentRunResult(status="completed", artifact=artifact)
