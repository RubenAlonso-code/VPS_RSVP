"""The in-memory enrichment-artifact repository (F7-03, ADR 0040 D4).

Runs are keyed by (document_id, content_version, model_version, schema_version) and kept in
ordinal order: `latest` returns the most recent run, `supersede` marks an earlier run superseded
without deleting it — provenance stays queryable, nothing is overwritten.
"""

from __future__ import annotations

from app.domain.enrichment import EnrichmentArtifact


class InMemoryEnrichmentArtifactRepository:
    """Per-key run history; `latest` is an honest None before the first run."""

    def __init__(self) -> None:
        self._runs: dict[tuple[str, int, str | None, str], list[EnrichmentArtifact]] = {}

    @staticmethod
    def _key(artifact: EnrichmentArtifact) -> tuple[str, int, str | None, str]:
        return (artifact.document_id, artifact.content_version, artifact.model_version, artifact.schema_version)

    def save(self, artifact: EnrichmentArtifact) -> None:
        self._runs.setdefault(self._key(artifact), []).append(artifact)

    def latest(self, document_id: str, *, content_version: int) -> EnrichmentArtifact | None:
        for runs in self._runs.values():
            if runs and runs[-1].document_id == document_id and runs[-1].content_version == content_version:
                return runs[-1]
        return None

    def list_runs(self, document_id: str, *, content_version: int) -> list[EnrichmentArtifact]:
        for runs in self._runs.values():
            if runs and runs[0].document_id == document_id and runs[0].content_version == content_version:
                return list(runs)
        return []

    def supersede(self, document_id: str, *, content_version: int, ordinal: int) -> bool:
        """Mark the run with this ordinal superseded, in place by replacement (D4)."""
        runs = self.list_runs(document_id, content_version=content_version)
        for index, artifact in enumerate(runs):
            if artifact.ordinal == ordinal and not artifact.superseded:
                runs[index] = EnrichmentArtifact(
                    document_id=artifact.document_id,
                    content_version=artifact.content_version,
                    model_version=artifact.model_version,
                    schema_version=artifact.schema_version,
                    ordinal=artifact.ordinal,
                    items=artifact.items,
                    parse_error=artifact.parse_error,
                    superseded=True,
                )
                self._runs[self._key(runs[index])] = runs
                return True
        return False
