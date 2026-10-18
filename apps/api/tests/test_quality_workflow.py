"""Quality states, source preview, and versioned correction (package F4-06, ADR 0026).

The tests pin:

- the quality model (S1): `derive_quality` is a deterministic pure function mapping the pipeline
  report's signals to `ok` / `partial` / `degraded` with stable enumerated reasons,
- persistence (S2): ingestion derives the quality from the extraction report and saves it with the
  version; legacy rows without quality read back as unknown, never a synthesized state,
- the source preview (S3): a node's original text is inspectable through the content service,
  read-only, by `version_id` and `stable_id`,
- language correction (S4): an idempotent job that re-extracts with `language_override` and
  appends the next contiguous version; a byte-identical correction confirms instead of duplicating,
- reproducible references (S5): the old version is unchanged, still readable, and version-scoped
  positions keep old sessions valid.

Hermetic unit tests: no database, no network. The SQL row-level behavior (quality columns, legacy
NULLs) is pinned in the container suite (`test_canonical_persistence.py`), which skips without a
database.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_quality_workflow.py -q`
"""

from __future__ import annotations

import dataclasses

import pytest
from app.domain.errors import InvalidValue
from app.domain.pipeline import build_document_from_text
from app.domain.quality import QualityState, derive_quality
from test_ingestion import BUCKET, DOCUMENT, TENANT, IngestionWorld, _actor


@pytest.fixture()
def world() -> IngestionWorld:
    return IngestionWorld()


def _ingested(world: IngestionWorld):
    """Seed, request, claim, and run one ingestion; return the world for chaining."""
    world.reseed_object(b"Simple plain text body for the quality workflow.\n")
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    return world


def _report(**overrides):
    """A real PipelineReport from the plain-text path, with OCR/container signals overlaid."""
    base = build_document_from_text("Some plain text body.").report
    return dataclasses.replace(base, **overrides)


# ------------------------------------------------------------------------------ quality model


def test_derive_quality_maps_report_signals_to_states() -> None:
    """S1: deterministic mapping from report signals to states with enumerated reasons."""
    assert derive_quality(_report()) == (QualityState.OK, ())

    unsupported = derive_quality(_report(unsupported_parts=("footnotes: 2",)))
    assert unsupported == (QualityState.PARTIAL, ("unsupported_parts_present",))

    unresolved = derive_quality(_report(ocr_candidate_pages=(2,)))
    assert unresolved == (QualityState.PARTIAL, ("ocr_pages_unresolved",))

    synthesized = derive_quality(_report(ocr_used_pages=(2,), ocr_min_confidence=0.8))
    assert synthesized == (QualityState.PARTIAL, ("ocr_pages_synthesized",))

    skipped = derive_quality(_report(ocr_candidate_pages=(2,), ocr_skipped_pages=(2,)))
    assert skipped == (QualityState.PARTIAL, ("ocr_pages_skipped",))

    degraded = derive_quality(_report(ocr_failed_pages=(2,)))
    assert degraded == (QualityState.DEGRADED, ("ocr_pages_failed",))

    # A known gap dominates every other signal: the document has unreadable pages.
    worst = derive_quality(_report(ocr_failed_pages=(2,), ocr_used_pages=(1,), unsupported_parts=("footnotes: 2",)))
    assert worst == (QualityState.DEGRADED, ("ocr_pages_failed",))


# ------------------------------------------------------------------------------ persistence


def test_ingestion_persists_the_derived_quality_state(world: IngestionWorld) -> None:
    """S2: the quality state is derived from the report and saved with the version."""
    _ingested(world)
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert stored.quality_state == "ok"
    assert stored.quality_reasons == ()


def test_a_degraded_pdf_persists_a_degraded_state(world: IngestionWorld) -> None:
    """S2: a PDF page with no text layer (OCR engine off) derives partial, not ok — visible uncertainty."""
    image_only_pdf = open_pdf_fixture("EMPTY_PAGE_PDF")
    world.reseed_object_with_type(image_only_pdf, "application/pdf")
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert stored.quality_state == "partial"
    assert "ocr_pages_unresolved" in stored.quality_reasons


# ------------------------------------------------------------------------------ source preview


def test_preview_returns_the_original_slice_for_a_node(world: IngestionWorld) -> None:
    """S3: the content service slices the immutable original for one node, read-only."""
    _ingested(world)
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    node = stored.document.nodes[0]
    service = world.content_service()
    preview = service.preview_node(
        actor=_actor(), document_id=DOCUMENT, version_id=stored.id, node_stable_id=node.stable_id
    )
    assert preview.text == node.original_text
    assert preview.span == node.span


def test_preview_refuses_an_unknown_node(world: IngestionWorld) -> None:
    """S3: an unknown stable_id is refused, not silently empty."""
    _ingested(world)
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    service = world.content_service()
    with pytest.raises(InvalidValue):
        service.preview_node(actor=_actor(), document_id=DOCUMENT, version_id=stored.id, node_stable_id="nope")


def test_preview_verifies_the_stored_digest(world: IngestionWorld) -> None:
    """R1-preview-digest (cleanup P1 item 9): a preview refuses bytes that no longer match the
    reference's recorded digest -- corruption is detected and refused, not sliced and served."""
    _ingested(world)
    reference = world.references.find_latest_for_document(TENANT, DOCUMENT)
    assert reference is not None
    original = b"Simple plain text body for the quality workflow.\n"
    assert len(original) == 49
    tampered = b"Simple plain text body for the quality workflow!\n"  # same length, one byte flipped
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=tampered, content_type="text/plain")
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    node = stored.document.nodes[0]
    service = world.content_service()
    with pytest.raises(InvalidValue, match="digest"):
        service.preview_node(actor=_actor(), document_id=DOCUMENT, version_id=stored.id, node_stable_id=node.stable_id)


# ------------------------------------------------------------------------------ correction


def test_language_correction_appends_a_version_and_keeps_old_references(world: IngestionWorld) -> None:
    """S4+S5: correction appends version 2; version 1 is unchanged and still readable."""
    _ingested(world)
    v1 = world.canonical.latest_version(DOCUMENT)
    assert v1 is not None
    v1_bytes = v1.document.to_json_bytes()

    outcome = world.service.run_language_correction(tenant_id=TENANT, document_id=DOCUMENT, language="es")
    assert outcome.version == 2

    v2 = world.canonical.latest_version(DOCUMENT)
    assert v2 is not None
    assert v2.document.language == "es"
    assert v2.version == 2
    # The old version is untouched and still readable: reproducible references (S5).
    assert world.canonical.get_version(DOCUMENT, 1) is not None
    assert world.canonical.get_version(DOCUMENT, 1).document.to_json_bytes() == v1_bytes


def test_byte_identical_correction_confirms_instead_of_duplicating(world: IngestionWorld) -> None:
    """S4: a correction that would produce identical content confirms the existing version."""
    _ingested(world)
    first = world.service.run_language_correction(tenant_id=TENANT, document_id=DOCUMENT, language="es")
    assert first.version == 2
    second = world.service.run_language_correction(tenant_id=TENANT, document_id=DOCUMENT, language="es")
    assert second.version == 2
    assert world.canonical.latest_version(DOCUMENT).version == 2


def test_correction_requests_are_idempotent_jobs(world: IngestionWorld) -> None:
    """S4: one (document, language) pair is exactly one correction job, ever."""
    _ingested(world)
    corrections = world.correction_service()
    first = corrections.request_language_correction(actor=_actor(), document_id=DOCUMENT, language="es")
    second = corrections.request_language_correction(actor=_actor(), document_id=DOCUMENT, language="es")
    assert first.job_id == second.job_id
    assert first == second  # same document, language, and job: one pair, one job, ever


def test_correction_refuses_an_absurd_language(world: IngestionWorld) -> None:
    """S4: the correction request validates the language before any job exists."""
    _ingested(world)
    corrections = world.correction_service()
    with pytest.raises(InvalidValue):
        corrections.request_language_correction(actor=_actor(), document_id=DOCUMENT, language="not a tag!")


# ------------------------------------------------------------------------------ helper


def open_pdf_fixture(name: str) -> bytes:
    """Import a hand-built PDF fixture from the F4-04 suite without duplicating it."""
    import test_pdf_ingestion

    return getattr(test_pdf_ingestion, name)
