"""EPUB ingestion with spine and navigation (package F4-03, ADR 0023).

The tests pin:

- the EPUB media type joining the closed binary set, routed by `BinaryRoutingExtractor`
  with no new service plumbing (ADR 0023 D1),
- the container verified by the shared archive-safety library (ADR 0023 D2): zip bombs,
  traversal entry names, encryption and not-a-zip are refused before any chapter is read,
- package/spine parsing (ADR 0023 D3): spine order is authoritative over manifest order;
  the package document and container.xml are read through hardened XML,
- the chapter text layer (ADR 0023 D4): one global layer, every block's span slices it
  exactly, extraction deterministic, multibyte/RTL content preserved, entities resolved,
- broken items become safe partial states, counted in `unsupported_parts`, never silent
  (ADR 0023 D5): malformed XML, DOCTYPE, missing items, non-XHTML media types, hrefs that
  resolve to nothing (including remote and traversal-shaped ones — never fetched, never
  resolved outside the container),
- scripts and styles never become content; DRM (`META-INF/encryption.xml`) is an honest
  rejection (ADR 0023 D6),
- the binary service path behaves as for DOCX: dedup on replay, declared charset unused.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_epub_ingestion.py -q`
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

# Deliberately a long, self-contained import block (round-3 finding 23, accepted): each
# integration test file wires its own world and fixtures inline instead of sharing a helpers
# module, so a reader can audit one file top-to-bottom without chasing shared state. Extract
# helpers only when a second file needs the exact same wiring, not for style.
from app.adapters.epub_extractor import EpubExtractor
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
    EPUB_CONTENT_TYPE,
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

CONTAINER_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
    "</container>"
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _actor() -> Actor:
    return Actor(user_id=OWNER, tenant_id=TENANT, role=Role.OWNER)


def _opf(manifest_items: str, spine_items: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Libro</dc:title></metadata>'
        f"<manifest>{manifest_items}</manifest>"
        f"<spine>{spine_items}</spine>"
        "</package>"
    )


def _item(item_id: str, href: str, media_type: str = "application/xhtml+xml") -> str:
    return f'<item id="{item_id}" href="{href}" media-type="{media_type}"/>'


def _itemref(item_id: str) -> str:
    return f'<itemref idref="{item_id}"/>'


def _chapter(title: str, *paragraphs: str, body_extra: str = "") -> str:
    body = f"<h1>{title}</h1>" + "".join(f"<p>{text}</p>" for text in paragraphs) + body_extra
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        f"<head><title>capítulo</title></head><body>{body}</body></html>"
    )


def _epub(entries: dict[str, bytes]) -> bytes:
    """A minimal-but-plausible EPUB container: mimetype first, then the parts the tests name."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _book(
    chapter_files: dict[str, str],
    *,
    manifest_items: list[str],
    spine_items: list[str],
    extra: dict[str, bytes] | None = None,
) -> bytes:
    entries: dict[str, bytes] = {
        "META-INF/container.xml": CONTAINER_XML.encode(),
        "OEBPS/content.opf": _opf("".join(manifest_items), "".join(spine_items)).encode(),
        **{f"OEBPS/{name}": text.encode() for name, text in chapter_files.items()},
        **(extra or {}),
    }
    return _epub(entries)


VALID_EPUB = _book(
    {
        "ch1.xhtml": _chapter("Introducción", "Primer párrafo del libro."),
        "ch2.xhtml": _chapter("Capítulo dos", "Texto del segundo capítulo."),
    },
    manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
    spine_items=[_itemref("ch1"), _itemref("ch2")],
)


def _texts(result: object) -> list[str]:
    return [node.original_text for node in result.document.nodes]  # type: ignore[attr-defined]


BROKEN_CHAPTER_EPUB = _book(
    {
        "ch1.xhtml": _chapter("Introducción", "Primer párrafo del libro."),
        "ch2.xhtml": "<p>roto",  # not well-formed XML: the walker refuses it (InvalidValue)
    },
    manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
    spine_items=[_itemref("ch1"), _itemref("ch2")],
)


def test_broken_chapter_is_a_distinct_reported_outcome() -> None:
    """Finding 15 (round 3) decision: a chapter the walker refuses is recorded as its own
    outcome — report.broken_chapters counts it — instead of vanishing into the generic
    unsupported list while the book continues."""
    result = EpubExtractor().extract(BROKEN_CHAPTER_EPUB)
    assert result.report.broken_chapters == 1
    assert any("Primer párrafo del libro." in text for text in _texts(result))


def test_whole_book_broken_chapters_count() -> None:
    """A book whose chapters all parse reports zero broken chapters."""
    assert EpubExtractor().extract(VALID_EPUB).report.broken_chapters == 0


def _headings(result: object) -> list[str]:
    return [node.original_text for node in result.document.nodes if node.type == "heading"]  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- content-type gate


def test_epub_content_type_joins_the_closed_set_as_binary() -> None:
    """`application/epub+zip` is ingestible and binary: it bypasses the decode ladder."""
    assert assert_ingestible_content_type(EPUB_CONTENT_TYPE) == EPUB_CONTENT_TYPE
    assert is_binary_content_type(EPUB_CONTENT_TYPE)


def test_router_sends_epub_to_the_epub_extractor() -> None:
    """The binary router dispatches the EPUB media type to its adapter."""
    result = BinaryRoutingExtractor().extract(VALID_EPUB, content_type=EPUB_CONTENT_TYPE)
    assert _headings(result) == ["Introducción", "Capítulo dos"]


def test_unknown_content_type_is_still_refused() -> None:
    """The closed-set refusal is unchanged: an unknown binary type never reaches an adapter."""
    with pytest.raises(InvalidValue, match="not a binary-ingestible type"):
        BinaryRoutingExtractor().extract(b"whatever", content_type="application/x-unknown")


# ------------------------------------------------------------------------------- happy path


def test_valid_epub_maps_chapters_in_spine_order() -> None:
    """Chapters arrive as headings and paragraphs in spine order."""
    result = EpubExtractor().extract(VALID_EPUB)
    assert _texts(result) == [
        "Introducción",
        "Primer párrafo del libro.",
        "Capítulo dos",
        "Texto del segundo capítulo.",
    ]


def test_manifest_order_does_not_override_spine_order() -> None:
    """Spine order is authoritative: the manifest may list chapters in any order."""
    epub = _book(
        {"ch1.xhtml": _chapter("Primero"), "ch2.xhtml": _chapter("Segundo")},
        manifest_items=[_item("ch2", "ch2.xhtml"), _item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ch2")],
    )
    assert _headings(EpubExtractor().extract(epub)) == ["Primero", "Segundo"]


def test_epub_spans_partition_the_text_layer_and_extraction_is_deterministic() -> None:
    """Every block's span slices the derived text layer exactly to its text; runs are identical."""
    first = EpubExtractor().extract(VALID_EPUB)
    second = EpubExtractor().extract(VALID_EPUB)
    assert first.document.to_json_bytes() == second.document.to_json_bytes()
    layer_bytes = "".join(f"{text}\n" for text in _texts(first)).encode("utf-8")
    for node in first.document.nodes:
        start, end = node.span.start, node.span.end
        assert layer_bytes[start:end].decode("utf-8") == node.original_text
    spans = sorted((node.span.start, node.span.end) for node in first.document.nodes)
    for (_, previous_end), (start, _) in pairwise(spans):
        assert start - previous_end == 1  # exactly one "\n" separator between blocks


def test_rtl_and_multibyte_content_is_preserved() -> None:
    """Multibyte and RTL text survive with exact span math over UTF-8 byte offsets."""
    epub = _book(
        {"ch1.xhtml": _chapter("التقرير", "Cuidado: el corpus crece — según la fuente.")},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
    )
    result = EpubExtractor().extract(epub)
    texts = _texts(result)
    assert "التقرير" in texts
    assert "Cuidado: el corpus crece — según la fuente." in texts
    for node in result.document.nodes:
        start, end = node.span.start, node.span.end
        assert len(node.original_text.encode("utf-8")) == end - start


def test_named_entities_are_resolved_instead_of_breaking_the_chapter() -> None:
    """Real-world named references (&nbsp;, &eacute;) become characters, not parse failures."""
    epub = _book(
        {"ch1.xhtml": _chapter("Résumé&nbsp;of&nbsp;prose", body_extra="<p>Caf&eacute; al laTeX.</p>")},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
    )
    texts = _texts(EpubExtractor().extract(epub))
    assert "Résumé\xa0of\xa0prose" in texts
    assert "Café al laTeX." in texts


def test_empty_spine_yields_a_valid_empty_canonical_document() -> None:
    """A package without spine items is valid: no blocks, no tokens, no crash."""
    epub = _book({}, manifest_items=[], spine_items=[])
    result = EpubExtractor().extract(epub)
    assert result.document.nodes == ()


# ------------------------------------------------------------------------ partial states


def test_broken_chapter_xml_becomes_a_counted_partial_state() -> None:
    """A malformed chapter is skipped and named; the rest of the book still ingests."""
    epub = _book(
        {"ch1.xhtml": _chapter("Sana"), "ch2.xhtml": "<html><body><p>truncado"},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ch2")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Sana"]
    assert "OEBPS/ch2.xhtml" in result.report.unsupported_parts


def test_chapter_doctype_is_counted_never_stored() -> None:
    """A DOCTYPE-carrying chapter is hostile input: skipped and counted, others still ingested."""
    hostile = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE html [<!ENTITY a "aaaaaaaaaa">]>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>&a;&a;</p></body></html>'
    )
    epub = _book(
        {"ch1.xhtml": _chapter("Sana"), "ch2.xhtml": hostile},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ch2")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Sana"]
    assert "OEBPS/ch2.xhtml" in result.report.unsupported_parts


def test_chapter_with_plain_html_doctype_extracts_text() -> None:
    """A DOCTYPE with no internal subset cannot declare entities: it is inert decoration
    (`<!DOCTYPE html>`), so the hardened walk strips it and reads the chapter."""
    chapter = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<!DOCTYPE html>"
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Texto legible.</p></body></html>'
    )
    epub = _book(
        {"ch1.xhtml": chapter},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
    )
    result = EpubExtractor().extract(epub)
    assert _texts(result) == ["Texto legible."]
    assert result.report.unsupported_parts == ()


def test_chapter_with_xhtml_11_public_doctype_extracts_text() -> None:
    """EPUB 2's XHTML 1.1 PUBLIC doctype declares no internal subset: accepted and stripped."""
    chapter = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Capítulo EPUB 2.</p></body></html>'
    )
    epub = _book(
        {"ch1.xhtml": chapter},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
    )
    result = EpubExtractor().extract(epub)
    assert _texts(result) == ["Capítulo EPUB 2."]
    assert result.report.unsupported_parts == ()


def test_chapter_doctype_with_system_and_internal_subset_is_still_rejected() -> None:
    """Only subset-free DOCTYPEs are inert: a `[` in the declaration (where entities would be
    declared) keeps the chapter refused, even with a SYSTEM id before the subset."""
    hostile = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE html SYSTEM "http://evil.example/x.dtd" [<!ENTITY a "aaaaaaaaaa">]>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>&a;&a;</p></body></html>'
    )
    epub = _book(
        {"ch1.xhtml": _chapter("Sana"), "ch2.xhtml": hostile},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ch2")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Sana"]
    assert "OEBPS/ch2.xhtml" in result.report.unsupported_parts


# A book whose every spine chapter is broken: one truncated, one declaring an entity subset.
ALL_BROKEN_EPUB = _book(
    {
        "ch1.xhtml": "<html><body><p>truncado",
        "ch2.xhtml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<!DOCTYPE html [<!ENTITY a "x">]>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>&a;</p></body></html>'
        ),
    },
    manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "ch2.xhtml")],
    spine_items=[_itemref("ch1"), _itemref("ch2")],
)


def test_book_with_no_extractable_text_ends_failed_never_ready() -> None:
    """S2: a book whose extraction yields zero tokens must end `failed` with a readable
    reason, never `ready` with an empty canonical document."""
    world = _World(ALL_BROKEN_EPUB)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    with pytest.raises(InvalidValue, match="no readable text") as excinfo:
        world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    # The worker's failure path records the same readable reason through `mark_failed`, which
    # is what ends the document in `failed`; nothing may have been persisted as `ready`.
    failed = world.service.mark_failed(
        document_id=DOCUMENT,
        tenant_id=TENANT,
        error=f"{type(excinfo.value).__name__}: {excinfo.value}",
        job_id=requested.job_id,
    )
    assert failed.status is DocumentProcessingStatus.FAILED
    assert failed.last_error is not None and "no readable text" in failed.last_error
    assert world.canonical.latest_version(DOCUMENT) is None


def test_missing_spine_item_becomes_a_counted_partial_state() -> None:
    """A spine idref without a manifest item is named in the report, never a crash."""
    epub = _book(
        {"ch1.xhtml": _chapter("Presente")},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ghost")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Presente"]
    assert "spine:ghost" in result.report.unsupported_parts


def test_chapter_href_not_in_the_container_is_counted() -> None:
    """A manifest href that names no container entry is a safe partial state."""
    epub = _book(
        {"ch1.xhtml": _chapter("Presente")},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("ch2", "missing.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ch2")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Presente"]
    assert "OEBPS/missing.xhtml" in result.report.unsupported_parts


def test_non_xhtml_chapter_is_counted_unsupported() -> None:
    """Spine items that are not XHTML chapters are counted, never parsed or guessed at."""
    epub = _book(
        {"ch1.xhtml": _chapter("Presente")},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("img", "cover.png", media_type="image/png")],
        spine_items=[_itemref("ch1"), _itemref("img")],
        extra={"OEBPS/cover.png": b"\x89PNG fake image bytes"},
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Presente"]
    assert "OEBPS/cover.png" in result.report.unsupported_parts


def test_remote_href_is_never_fetched() -> None:
    """A remote href is counted and ignored: ingestion performs no network access, ever."""
    epub = _book(
        {"ch1.xhtml": _chapter("Presente")},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("ext", "https://evil.example/x.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("ext")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Presente"]
    assert any("evil.example" in part for part in result.report.unsupported_parts)


def test_traversal_href_is_never_resolved_outside_the_container() -> None:
    """A traversal-shaped href normalizes into the container namespace: it names no verified
    entry (entry names never contain `..`), so it is a partial state, never a read outside."""
    epub = _book(
        {"ch1.xhtml": _chapter("Presente")},
        manifest_items=[_item("ch1", "ch1.xhtml"), _item("evil", "../secrets.xhtml")],
        spine_items=[_itemref("ch1"), _itemref("evil")],
    )
    result = EpubExtractor().extract(epub)
    assert _headings(result) == ["Presente"]
    assert "secrets.xhtml" in result.report.unsupported_parts


# ----------------------------------------------------------------- container-level rejections


def test_drm_container_is_refused_honestly() -> None:
    """`META-INF/encryption.xml` means DRM: refused with a named reason, not partially read."""
    epub = _book(
        {"ch1.xhtml": _chapter("Cifrada")},
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
        extra={"META-INF/encryption.xml": b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"/>'},
    )
    with pytest.raises(InvalidValue, match="DRM"):
        EpubExtractor().extract(epub)


def test_missing_container_xml_is_refused() -> None:
    """No `META-INF/container.xml` means this is not an EPUB we can even locate."""
    epub = _epub({"OEBPS/content.opf": _opf("", "").encode()})
    with pytest.raises(InvalidValue, match=r"container\.xml"):
        EpubExtractor().extract(epub)


def test_container_xml_without_rootfile_is_refused() -> None:
    """A container that names no package document is refused, not guessed."""
    broken = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles/></container>'
    )
    epub = _epub({"META-INF/container.xml": broken.encode()})
    with pytest.raises(InvalidValue, match="rootfile"):
        EpubExtractor().extract(epub)


def test_missing_package_document_is_refused() -> None:
    """The package document the container names must exist; its absence is a rejection."""
    epub = _epub({"META-INF/container.xml": CONTAINER_XML.encode()})
    with pytest.raises(InvalidValue, match="package"):
        EpubExtractor().extract(epub)


def test_not_a_zip_at_all_is_invalid_value() -> None:
    """Random bytes are a typed validation error, never a crash."""
    with pytest.raises(InvalidValue, match="not a readable zip"):
        EpubExtractor().extract(b"this is not a zip container")


def test_zip_bomb_is_refused_through_the_epub_path() -> None:
    """The shared archive-safety envelope holds for EPUB: a high-ratio entry is refused."""
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", CONTAINER_XML)
        archive.writestr("OEBPS/content.opf", _opf("", ""))
        archive.writestr("OEBPS/bomb.bin", b"\x00" * (8 * 1024 * 1024))
    with pytest.raises(InvalidValue, match="ratio"):
        EpubExtractor().extract(bomb.getvalue())


def test_script_and_style_content_is_never_stored() -> None:
    """Active content is machinery, not document: its text never reaches the canonical model."""
    epub = _book(
        {
            "ch1.xhtml": _chapter(
                "Título",
                "Párrafo legible.",
                body_extra="<script>alert('xss')</script><style>p { color: red }</style>",
            )
        },
        manifest_items=[_item("ch1", "ch1.xhtml")],
        spine_items=[_itemref("ch1")],
    )
    texts = " ".join(_texts(EpubExtractor().extract(epub)))
    assert "alert" not in texts
    assert "color: red" not in texts
    assert "Párrafo legible." in texts


# --------------------------------------------------------------------------- service path


class _World:
    """One composed ingestion service over in-memory adapters, seeded with an EPUB object."""

    def __init__(self, original: bytes, *, content_type: str = EPUB_CONTENT_TYPE) -> None:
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
            Document(id=DOCUMENT, tenant_id=TENANT, owner_user_id=OWNER, title="Libro", created_at=BASE_TIME)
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


def test_epub_ingestion_persists_the_canonical_version() -> None:
    """The run path branches before the decode ladder: EPUB bytes go to the binary extractor."""
    world = _World(VALID_EPUB)
    outcome = _run_one_ingestion(world)
    assert outcome.version == 1
    assert outcome.skipped_persisting is False
    assert outcome.fallback_latin1 is False
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.READY
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert stored.original_sha256 == _sha256(VALID_EPUB)


def test_epub_rerun_of_persisted_bytes_never_duplicates() -> None:
    """The dedup contract holds on the EPUB path: a replay confirms, never re-persists."""
    world = _World(VALID_EPUB)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.skipped_persisting is True
    assert len(world.canonical.saved) == 1


def test_epub_ingestion_ignores_the_declared_charset() -> None:
    """A declared charset is accepted but unused on the binary path: no decode rung runs."""
    world = _World(VALID_EPUB)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    existing = world.processing.get(TENANT, DOCUMENT)
    assert existing is not None
    world.processing.save(replace(existing, declared_charset="latin-1"))
    world.jobs.claim(job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.version == 1
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert any("Introducción" in node.original_text for node in stored.document.nodes)
