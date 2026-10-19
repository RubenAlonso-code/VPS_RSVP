"""DOCX ingestion with archive safety (package F4-02, ADR 0022).

The tests pin:

- the DOCX media type joining the closed ingestion set as the first binary type, with the
  service branching before the decode ladder and handing integrity-verified bytes to a
  `BinaryExtractor`,
- the archive safety contract (ADR 0022 D3): entry count, total/per-entry expanded bytes,
  compression ratio, path traversal, symlinks, duplicate names, encryption, DOCTYPE/entities,
  and the wall-clock deadline each refuse with a typed error naming the offending entry,
- the text-layer span discipline (ADR 0022 D1): every canonical span slices the derived text
  layer exactly to its `original_text`, and extraction is deterministic,
- the VS2 mapping (ADR 0022 D5): headings, paragraphs, tables flattened per row, hyperlinks as
  anchor text, list markers never fabricated, unsupported parts counted in the report,
- macros are an honest rejection, never a silent strip.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_docx_ingestion.py -q`
"""

from __future__ import annotations

import hashlib
import io
import uuid
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise

import pytest
from app.adapters.archive_safety import ArchiveLimits, ArchiveRejected, safe_zip
from app.adapters.docx_extractor import DocxExtractor
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
)
from app.adapters.routing_extractor import BinaryRoutingExtractor
from app.application.ingestion import IngestionService
from app.application.jobs import JobService
from app.application.ports import Clock, IdGenerator
from app.domain.authorization import Actor
from app.domain.canonical import CanonicalVersionRecord
from app.domain.errors import InvalidValue
from app.domain.identity import Role
from app.domain.ingestion import (
    DOCX_CONTENT_TYPE,
    HTML_CONTENT_TYPE,
    MARKDOWN_CONTENT_TYPE,
    TXT_CONTENT_TYPE,
    DocumentProcessingStatus,
    assert_ingestible_content_type,
    is_binary_content_type,
)
from app.domain.uploads import Document, ObjectReference

BASE_TIME = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
TENANT = "11111111-1111-1111-1111-111111111111"
OWNER = "22222222-2222-2222-2222-222222222222"
DOCUMENT = "44444444-4444-4444-4444-444444444444"
BUCKET = "rsvp-private"
KEY = f"{TENANT}/uploads/{DOCUMENT}"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

MINIMAL_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)
MINIMAL_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _actor() -> Actor:
    return Actor(user_id=OWNER, tenant_id=TENANT, role=Role.OWNER)


def _document_xml(body_children: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>{body_children}</w:body></w:document>'
    )


def _paragraph(text: str, *, style: str | None = None, numbered: bool = False) -> str:
    props = ""
    if style is not None or numbered:
        inner = f'<w:pStyle w:val="{style}"/>' if style else ""
        if numbered:
            inner += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        props = f"<w:pPr>{inner}</w:pPr>"
    return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _table_row(*cells: str) -> str:
    row = "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in cells)
    return f"<w:tbl><w:tr>{row}</w:tr></w:tbl>"


def _docx(document_xml: str, extra_entries: dict[str, bytes] | None = None) -> bytes:
    """A minimal-but-plausible DOCX container: the parts our contract names, nothing more."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", MINIMAL_CONTENT_TYPES)
        archive.writestr("_rels/.rels", MINIMAL_RELS)
        archive.writestr("word/document.xml", document_xml.encode())
        for name, payload in (extra_entries or {}).items():
            archive.writestr(name, payload)
    return buffer.getvalue()


VALID_DOCX = _docx(
    _document_xml(
        _paragraph("Informe de pruebas", style="Heading1")
        + _paragraph("Primer párrafo con contenido.")
        + _table_row("Nombre", "Valor")
    )
)

# Structurally nested: the outer row's second cell holds a paragraph plus two nested one-row
# tables (the shape _table_row cannot express).
NESTED_TABLE_DOCX = _docx(
    _document_xml(
        "<w:tbl><w:tr>"
        "<w:tc><w:p><w:r><w:t>Exterior</w:t></w:r></w:p></w:tc>"
        "<w:tc>"
        "<w:p><w:r><w:t>Celda con anidada</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>AnidadoA</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>AnidadoB</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:tc>"
        "</w:tr></w:tbl>"
    )
)


# --------------------------------------------------------------------------- content-type gate


def test_docx_content_type_joins_the_closed_set_as_binary() -> None:
    """The gate accepts the DOCX media type; it is binary, and the text types stay non-binary."""
    assert assert_ingestible_content_type(DOCX_CONTENT_TYPE) == DOCX_CONTENT_TYPE
    assert assert_ingestible_content_type(TXT_CONTENT_TYPE) == TXT_CONTENT_TYPE
    assert is_binary_content_type(DOCX_CONTENT_TYPE) is True
    assert is_binary_content_type(TXT_CONTENT_TYPE) is False
    assert is_binary_content_type(MARKDOWN_CONTENT_TYPE) is False
    assert is_binary_content_type(HTML_CONTENT_TYPE) is False


def test_unknown_content_type_is_still_refused() -> None:
    with pytest.raises(InvalidValue):
        assert_ingestible_content_type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------------------ extractor map


def test_valid_docx_maps_headings_paragraphs_and_tables() -> None:
    """Headings keep their level; tables flatten per row with the shared cell join."""
    result = DocxExtractor().extract(VALID_DOCX)
    document = result.document
    headings = [node for node in document.nodes if node.type == "heading"]
    paragraphs = [node for node in document.nodes if node.type == "paragraph"]
    assert [heading.level for heading in headings] == [1]
    assert headings[0].original_text == "Informe de pruebas"
    assert any(node.original_text == "Primer párrafo con contenido." for node in paragraphs)
    assert any(node.original_text == "Nombre · Valor" for node in paragraphs)


def test_nested_table_rows_are_counted_not_silent() -> None:
    """Finding 14 (round 3) decision: nested-table rows degrade into the containing cell's
    content by design, but the degradation is recorded — one report count per nested row,
    never silent."""
    result = DocxExtractor().extract(NESTED_TABLE_DOCX)
    assert result.report.nested_table_rows_degraded == 2


def test_flat_tables_degrade_nothing() -> None:
    """A flat (depth-1) table degrades no rows: the count stays zero."""
    assert DocxExtractor().extract(VALID_DOCX).report.nested_table_rows_degraded == 0


def test_docx_spans_partition_the_text_layer_and_extraction_is_deterministic() -> None:
    """Block spans tile the layer with single-byte newline separators; reruns are identical."""
    document = DocxExtractor().extract(VALID_DOCX).document
    spans = sorted((node.span.start, node.span.end) for node in document.nodes)
    for (_, end), (start, _) in pairwise(spans):
        assert start - end == 1  # exactly one "\n" separator between blocks
    second = DocxExtractor().extract(VALID_DOCX)
    assert document.to_json_bytes() == second.document.to_json_bytes()


def test_hyperlink_degrades_to_anchor_text_and_lists_never_fabricate_markers() -> None:
    """Links contribute their anchor text (no href in the model); numbering adds no digits."""
    hyperlink_paragraph = '<w:p><w:hyperlink r:id="rId1"><w:r><w:t>enlace</w:t></w:r></w:hyperlink></w:p>'
    body = _paragraph("Intro") + hyperlink_paragraph + _paragraph("Elemento uno", numbered=True)
    result = DocxExtractor().extract(_docx(_document_xml(body)))
    texts = [node.original_text for node in result.document.nodes]
    assert any("enlace" in text for text in texts)
    assert not any(text.startswith("1.") or text.startswith("- ") for text in texts)


def test_unsupported_parts_are_counted_not_silently_dropped() -> None:
    """Footnote parts are named in the report; document.xml still produces its blocks."""
    docx = _docx(
        _document_xml(_paragraph("Cuerpo principal.")),
        extra_entries={"word/footnotes.xml": b"<w:footnotes/>"},
    )
    result = DocxExtractor().extract(docx)
    assert "word/footnotes.xml" in result.report.unsupported_parts
    assert any(node.original_text == "Cuerpo principal." for node in result.document.nodes)


def test_macro_package_is_refused_honestly() -> None:
    """A macro part is a rejection naming the reason — never a silent strip."""
    docx = _docx(
        _document_xml(_paragraph("Cuerpo principal.")),
        extra_entries={"word/vbaProject.bin": b"\x00\x01macro bytes"},
    )
    with pytest.raises(InvalidValue, match="macro"):
        DocxExtractor().extract(docx)


def test_doctype_and_entities_are_refused_at_the_xml_front_door() -> None:
    """Billion-laughs-style DOCTYPE declarations die before any expansion is attempted."""
    evil = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE document [<!ENTITY a "aaaa">]>'
        f'<w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>'
    )
    with pytest.raises(InvalidValue):
        DocxExtractor().extract(_docx(evil))


def test_empty_document_yields_a_valid_empty_canonical_document() -> None:
    """An empty body is valid: no blocks, no tokens, no crash."""
    result = DocxExtractor().extract(_docx(_document_xml("")))
    assert result.document.nodes == ()


# --------------------------------------------------------------------------- archive safety


def test_archive_limits_defaults_are_pinned() -> None:
    """The safety defaults are part of the contract; changing them is a deliberate act."""
    limits = ArchiveLimits()
    assert limits.max_entries == 512
    assert limits.max_total_expanded_bytes == 64 * 1024 * 1024
    assert limits.max_entry_expanded_bytes == 32 * 1024 * 1024
    assert limits.max_compression_ratio == 200
    assert limits.deadline_seconds == 10.0


def test_zip_bomb_compression_ratio_is_refused() -> None:
    """A highly compressible entry beyond the ratio cap is refused before expansion."""
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/huge.xml", b"0" * (4 * 1024 * 1024))
    with pytest.raises(InvalidValue, match="ratio"):
        safe_zip(bomb.getvalue())


def test_total_expanded_bytes_cap_is_enforced() -> None:
    """The sum of declared expanded sizes may not exceed the total cap."""
    limits = ArchiveLimits(max_total_expanded_bytes=1000)
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("a.xml", b"x" * 900)
        archive.writestr("b.xml", b"x" * 900)
    with pytest.raises(InvalidValue, match="total"):
        safe_zip(container.getvalue(), limits)


def test_per_entry_expanded_cap_is_enforced() -> None:
    """A member declaring more expanded bytes than the per-entry cap is refused at open time."""
    limits = ArchiveLimits(max_entry_expanded_bytes=100)
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("big.xml", b"x" * 500)
    with pytest.raises(InvalidValue, match="entry"):
        safe_zip(container.getvalue(), limits)


def test_entry_count_cap_is_enforced() -> None:
    limits = ArchiveLimits(max_entries=2)
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("a.xml", b"a")
        archive.writestr("b.xml", b"b")
        archive.writestr("c.xml", b"c")
    with pytest.raises(InvalidValue, match="entries"):
        safe_zip(container.getvalue(), limits)


@pytest.mark.parametrize(
    "name",
    ["../evil.xml", "/abs/path.xml", "a\\b.xml"],
    ids=["dotdot", "absolute", "backslash"],
)
def test_path_traversal_names_are_refused(name: str) -> None:
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr(name, b"x")
    with pytest.raises(InvalidValue):
        safe_zip(container.getvalue())


def test_symlink_entries_are_refused() -> None:
    """A symlink entry is refused — never materialized, never followed."""
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        info = zipfile.ZipInfo("word/link.xml")
        info.external_attr = 0o120777 << 16
        archive.writestr(info, b"/etc/passwd")
    with pytest.raises(InvalidValue, match="symlink"):
        safe_zip(container.getvalue())


def test_read_rechecks_the_deadline_inside_the_loop() -> None:
    """R1-deadline-read-loop (cleanup P1 item 6): the per-chunk loop re-enforces the deadline,
    so a slowly expanding entry cannot keep reading on past it."""
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("big.xml", b"x" * 262144)  # four 64 KiB chunks
    handle = safe_zip(container.getvalue(), ArchiveLimits())
    calls = {"count": 0}

    def counting() -> None:
        calls["count"] += 1
        if calls["count"] > 2:  # the pre-open check and the first chunk are fine; the loop must keep checking
            raise ArchiveRejected("extraction exceeded the 10.0s deadline")

    handle._check_deadline = counting  # type: ignore[method-assign]
    with pytest.raises(ArchiveRejected):
        handle.read("big.xml")
    assert calls["count"] > 2  # the raise came from inside the loop, not the pre-open check


def test_encrypted_entry_is_a_typed_rejection() -> None:
    """R1-encrypted-open-runtime-error (cleanup P1 item 7): zipfile's encrypted-entry
    RuntimeError maps to the typed archive rejection, not an unhandled 500."""
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("word/document.xml", b"<x/>")
    handle = safe_zip(container.getvalue(), ArchiveLimits())

    def encrypted(name: object, *args: object, **kwargs: object) -> object:
        raise RuntimeError(f"File {name!r} is encrypted, password required for extraction")

    handle._archive.open = encrypted  # type: ignore[method-assign]
    with pytest.raises(ArchiveRejected, match="encrypted"):
        handle.read("word/document.xml")


def test_duplicate_entry_names_are_refused() -> None:
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("word/document.xml", b"<one/>")
        archive.writestr("word/document.xml", b"<two/>")
    with pytest.raises(InvalidValue, match="duplicate"):
        safe_zip(container.getvalue())


def test_encrypted_entries_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """An entry whose flag declares encryption is refused: its cost cannot be bounded.

    zipfile's writer never produces that flag itself, so the test marks the reader's view of the
    entries — the contract under test is what the scanner does with a container that declares
    encryption, exactly what a hostile producer would hand it.
    """

    class _MarkedZipFile(zipfile.ZipFile):
        def infolist(self) -> list[zipfile.ZipInfo]:
            infos = super().infolist()
            for info in infos:
                info.flag_bits |= 0x1
            return infos

    monkeypatch.setattr("app.adapters.archive_safety.zipfile.ZipFile", _MarkedZipFile)
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("word/document.xml", b"ciphertext")
    with pytest.raises(InvalidValue, match="encrypt"):
        safe_zip(container.getvalue())


def test_deadline_overrun_is_refused() -> None:
    """A deadline already exceeded refuses immediately — the clock is checked from the start."""
    limits = ArchiveLimits(deadline_seconds=0.0)
    container = io.BytesIO()
    with zipfile.ZipFile(container, "w") as archive:
        archive.writestr("word/document.xml", b"<x/>")
    with pytest.raises(InvalidValue, match="deadline"):
        safe_zip(container.getvalue(), limits)


# ---------------------------------------------------------------------------- binary service path


class _World:
    """One composed ingestion service over in-memory adapters, seeded with a DOCX object."""

    def __init__(self, original: bytes, *, content_type: str = DOCX_CONTENT_TYPE) -> None:
        self.documents = InMemoryDocumentRepository()
        self.references = InMemoryObjectReferenceRepository()
        self.processing = InMemoryDocumentProcessingRepository()
        self.canonical = _RecordingCanonical()
        self.storage = InMemoryObjectStorage()
        self.audit = RecordingAuditLog()
        self.clock: Clock = FixedClock(start=BASE_TIME)
        self.identifiers: IdGenerator = _UuidIds()
        self.jobs = JobService(
            jobs=InMemoryJobRepository(),
            publisher=InMemoryJobPublisher(),
            identifiers=self.identifiers,
            clock=self.clock,
            audit=self.audit,
        )
        self.service = IngestionService(
            documents=self.documents,
            object_references=self.references,
            processing=self.processing,
            canonical=self.canonical,  # type: ignore[arg-type] - the recording fake implements the port
            storage=self.storage,
            jobs=self.jobs,
            extractor=_TextStub(),
            binary_extractor=BinaryRoutingExtractor(),
            identifiers=self.identifiers,
            clock=self.clock,
            audit=self.audit,  # type: ignore[arg-type] - the recording fake implements the port
            bucket=BUCKET,
            max_ingest_bytes=1024 * 1024,
        )
        self.documents.add(
            Document(id=DOCUMENT, tenant_id=TENANT, owner_user_id=OWNER, title="Informe", created_at=BASE_TIME)
        )
        self.storage.put_object(bucket=BUCKET, key=KEY, data=original, content_type=content_type)
        self.references.add(
            ObjectReference(
                id=str(uuid.uuid4()),
                tenant_id=TENANT,
                bucket=BUCKET,
                key=KEY,
                size_bytes=len(original),
                content_type=content_type,
                sha256_hex=_sha256(original),
                upload_id=str(uuid.uuid4()),
                document_id=DOCUMENT,
                created_at=BASE_TIME,
            )
        )


class _RecordingCanonical:
    """The canonical repository fake: stores real records and answers latest_version."""

    def __init__(self) -> None:
        self.saved: list[tuple[str, int, str]] = []
        self._versions: dict[tuple[str, int], CanonicalVersionRecord] = {}

    def save_version(
        self,
        document_id: str,
        document: object,
        *,
        version_id: str,
        version: int,
        original_sha256: str,
        created_at: object,
        quality_state: str | None = None,
        quality_reasons: tuple[str, ...] = (),
    ) -> CanonicalVersionRecord:
        record = CanonicalVersionRecord(
            id=version_id,
            document_id=document_id,
            version=version,
            document=document,  # type: ignore[arg-type] - the service passes a validated document
            original_sha256=original_sha256,
            created_at=created_at,  # type: ignore[arg-type]
            quality_state=quality_state,
            quality_reasons=quality_reasons,
        )
        self._versions[(document_id, version)] = record
        self.saved.append((document_id, version, original_sha256))
        return record

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        versions = [key[1] for key in self._versions if key[0] == document_id]
        return self._versions[(document_id, max(versions))] if versions else None


class _TextStub:
    """A text extractor stub: the binary-path tests never route through it."""

    def extract(self, text: str, content_type: str = TXT_CONTENT_TYPE) -> object:
        raise AssertionError(f"the text path must not run for {content_type}")


class _UuidIds:
    """The IdGenerator port with real uuid4 identifiers."""

    def new_id(self) -> str:
        return str(uuid.uuid4())


def _run_one_ingestion(world: _World) -> object:
    """Request, claim, and run one ingestion over the world's seeded object."""
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    return world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)


def test_docx_ingestion_persists_the_canonical_version() -> None:
    """The run path branches before the decode ladder: DOCX bytes go to the binary extractor."""
    world = _World(VALID_DOCX)
    outcome = _run_one_ingestion(world)
    assert outcome.version == 1
    assert outcome.skipped_persisting is False
    assert outcome.fallback_latin1 is False
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.READY
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert stored.original_sha256 == _sha256(VALID_DOCX)


def test_docx_rerun_of_persisted_bytes_never_duplicates() -> None:
    """The dedup contract holds on the binary path: a replay confirms, never re-persists."""
    world = _World(VALID_DOCX)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.skipped_persisting is True
    assert len(world.canonical.saved) == 1


def test_docx_ingestion_ignores_the_declared_charset() -> None:
    """A declared charset is accepted but unused on the binary path: no decode rung runs."""
    world = _World(VALID_DOCX)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    existing = world.processing.get(TENANT, DOCUMENT)
    assert existing is not None
    world.processing.save(replace(existing, declared_charset="latin-1"))
    world.jobs.claim(job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.version == 1
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    texts = [node.original_text for node in stored.document.nodes]
    assert any("Informe de pruebas" in text for text in texts)


def test_text_path_still_decodes_through_the_ladder() -> None:
    """Previous behavior still holds: text types keep the decode ladder and its fallback flag."""
    from app.adapters.routing_extractor import RoutingExtractor

    world = _World("Información en latin-1: ñ".encode("latin-1"), content_type=TXT_CONTENT_TYPE)
    world.service = IngestionService(
        documents=world.documents,
        object_references=world.references,
        processing=world.processing,
        canonical=world.canonical,  # type: ignore[arg-type]
        storage=world.storage,
        jobs=world.jobs,
        extractor=RoutingExtractor(),
        binary_extractor=BinaryRoutingExtractor(),
        identifiers=world.identifiers,
        clock=world.clock,
        audit=world.audit,  # type: ignore[arg-type]
        bucket=BUCKET,
        max_ingest_bytes=1024 * 1024,
    )
    outcome = _run_one_ingestion(world)
    assert outcome.fallback_latin1 is True
    assert outcome.version == 1
