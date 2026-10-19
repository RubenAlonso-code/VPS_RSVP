"""The pure text-to-canonical-document pipeline: normalization + tokenization + assembly (F2-02).

The single entry point (:func:`build_document_from_text`) takes plain text and returns a validated
:class:`CanonicalDocument` (F2-01) plus a report of everything the pipeline decided. Pure domain:
no I/O, no adapters, no randomness — the same bytes in, byte-identical document out (pinned by a
determinism test).

Structure comes from the text itself: blank-line-separated paragraph blocks become ``paragraph``
nodes, form feeds become ``page_break`` nodes. Richer structures (headings, lists, tables, code)
belong to the format extractors (F2-03 and beyond); this pipeline is the shared normalization and
tokenization stage every extractor feeds through.

Two versioned contracts are stamped into the report — ``NORMALIZATION_CONFIG_VERSION`` and
``TOKENIZER_POLICY_VERSION`` — so a rebuild (F2-03's retry path) can prove it is running the same
pipeline that produced a document. Rebuilding across versions is a decision, never an accident.

The round-trip bar, enforced here and re-checked by the model's own validators:

- every node's span, sliced over the original bytes, reproduces that node's ``original_text``;
- every token's span sits inside its node's span (original byte space — the only space F2-01
  accepts), and slicing the original by a token span yields the exact source bytes it stands for;
- tokens are dense from 0 per node, in order, so ``CanonicalDocument`` validation passes.

Chunk indexes are derived, not stored: :class:`PipelineResult` exposes one per document token
(document order), computed with the sentence-boundary preference of ``TokenizerConfig.chunk_size``,
with node boundaries always forcing a fresh sentence.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from app.domain.canonical import (
    CANONICAL_SCHEMA_VERSION,
    MAX_NODE_TEXT_LENGTH,
    CanonicalDocument,
    CanonicalNode,
    CanonicalToken,
    CodeBlockNode,
    HeadingNode,
    NodeType,
    PageBreakNode,
    ParagraphNode,
    SourceBbox,
    SourceSpan,
    assign_stable_ids,
    build_canonical_document,
)
from app.domain.normalization import (
    NORMALIZATION_CONFIG_VERSION,
    NormalizationConfig,
    NormalizationReport,
    NormalizedBlock,
    NormalizedText,
    normalize,
    split_blocks,
)
from app.domain.tokenization import (
    TOKENIZER_POLICY_VERSION,
    DetectedLanguage,
    TokenizationReport,
    TokenizerConfig,
    assign_chunks,
    detect_language,
    tokenize,
)

_SENTENCE_GAP_BETWEEN_NODES = 1_000_000  # node boundaries always force a sentence change for chunking


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """The versioned pipeline contract: one normalization config, one tokenizer config.

    ``language_override`` short-circuits detection when the caller knows better (the upload's
    declaration, or the user's correction); it still goes through the canonical model's BCP-47
    shape validation either way.
    """

    normalization: NormalizationConfig = field(default_factory=NormalizationConfig)
    tokenizer: TokenizerConfig = field(default_factory=TokenizerConfig)
    language_override: str | None = None


@dataclass(frozen=True, slots=True)
class PipelineReport:
    """Everything the pipeline decided, for the result record and the F2-03 retry path."""

    language: DetectedLanguage
    normalization: NormalizationReport
    tokenization: TokenizationReport
    block_count: int
    paragraph_count: int
    page_break_count: int
    # Content-bearing parts a container adapter found but did not ingest (ADR 0022 D5): counted,
    # never silently dropped. Empty for every format without such parts (text, Markdown, HTML).
    unsupported_parts: tuple[str, ...] = ()
    # Paged-format evidence (ADR 0024 D7): total pages seen and the pages whose extraction failed
    # the quality floor — the exact input F4-05's OCR selection consumes. Empty for text formats.
    page_count: int = 0
    ocr_candidate_pages: tuple[int, ...] = ()
    # Selective OCR accounting (ADR 0025 D5): pages the optional second pass read, failed, or
    # skipped for budget, plus the lowest confidence it reported. Empty/None without OCR.
    ocr_used_pages: tuple[int, ...] = ()
    ocr_failed_pages: tuple[int, ...] = ()
    ocr_skipped_pages: tuple[int, ...] = ()
    ocr_min_confidence: float | None = None
    nested_table_rows_degraded: int = 0
    broken_chapters: int = 0


@dataclass(frozen=True, slots=True)
class PipelineResult:
    """The validated document, its derived chunk indexes, and the report of how it was produced.

    ``chunk_indexes`` has exactly one entry per ``document.tokens`` entry (document order).
    """

    document: CanonicalDocument
    chunk_indexes: tuple[int, ...]
    report: PipelineReport


@dataclass(frozen=True, slots=True)
class ExtractedBlock:
    """One format-extracted block, ready for the shared canonical builder (package F4-01).

    ``kind`` is ``paragraph`` | ``heading`` | ``code`` | ``page_break``. ``text`` is the plain
    reading text (markup stripped); ``byte_span`` points into the immutable original the format
    adapter decoded. Structural containers (lists, tables, quotes) flatten to paragraphs in F4-01 —
    the reading experience needs tokens, and the original bytes stay reachable through the span
    (ADR 0021).
    """

    kind: str
    text: str
    byte_span: tuple[int, int]
    level: int | None = None
    language: str | None = None
    # Paged-format evidence (ADR 0024 D3): set by the PDF adapter, None everywhere else. Additive
    # with no schema break — nodes carry it, every other consumer ignores it.
    source_bbox: SourceBbox | None = None


def _nodes_from_blocks(
    original_text: str,
    blocks: Sequence[ExtractedBlock],
    cfg: PipelineConfig,
) -> tuple[tuple[CanonicalNode, ...], dict[int, NormalizedText]]:
    """Build validated pre-assignment nodes from extracted blocks, with per-paragraph buffers.

    Returns the nodes (``stable_id`` empty) and, per paragraph-node index, the ``NormalizedText``
    the tokenizer runs on. The format path tokenizes the block's *original* slice: markup markers
    are punctuation the tokenizer strips, so every token span lands exactly on the word it reads —
    no offset alignment heuristics.
    """
    original_bytes = original_text.encode("utf-8")
    nodes: list[CanonicalNode] = []
    paragraph_sources: dict[int, NormalizedText] = {}
    for block in blocks:
        if block.kind not in {"paragraph", "heading", "code", "page_break"}:
            raise ValueError(f"unknown extracted block kind {block.kind!r}")
        if len(block.text) > MAX_NODE_TEXT_LENGTH:
            raise ValueError(
                f"extracted block exceeds the node text bound "
                f"({len(block.text)} > {MAX_NODE_TEXT_LENGTH} characters); "
                "the format adapter owns the oversized-input decision"
            )
        start, end = block.byte_span
        if not (0 <= start <= end <= len(original_bytes)):
            raise ValueError(f"extracted block span [{start}, {end}) is outside the original")
        span = SourceSpan(start=start, end=end)
        original_slice = original_bytes[start:end].decode("utf-8")
        ordinal = len(nodes)
        if block.kind == "paragraph":
            normalized, _ = normalize(block.text, cfg.normalization)
            nodes.append(
                ParagraphNode(
                    type=NodeType.PARAGRAPH,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_slice,
                    normalized_text=normalized.text,
                    source_bbox=block.source_bbox,
                )
            )
            # Tokens come from the block's *original* slice: format markers are punctuation the
            # tokenizer strips, so every token span lands exactly on the word it reads, with no
            # offset alignment heuristics. The slice's buffer is local; shift it to absolute.
            source, _ = normalize(original_slice, cfg.normalization)
            paragraph_sources[ordinal] = NormalizedText(
                text=source.text,
                byte_starts=tuple(offset + start for offset in source.byte_starts),
                byte_ends=tuple(offset + start for offset in source.byte_ends),
                original_byte_length=len(original_bytes),
            )
        elif block.kind == "heading":
            normalized, _ = normalize(block.text, cfg.normalization)
            nodes.append(
                HeadingNode(
                    type=NodeType.HEADING,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_slice,
                    normalized_text=normalized.text,
                    level=block.level if block.level is not None else 0,
                    source_bbox=block.source_bbox,
                )
            )
        elif block.kind == "code":
            nodes.append(
                CodeBlockNode(
                    type=NodeType.CODE_BLOCK,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_slice,
                    normalized_text=block.text,
                    code_language=block.language,
                    fenced=True,
                    source_bbox=block.source_bbox,
                )
            )
        else:
            nodes.append(
                PageBreakNode(
                    type=NodeType.PAGE_BREAK,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_slice,
                    normalized_text=block.text,
                    source_bbox=block.source_bbox,
                )
            )
    return tuple(nodes), paragraph_sources


def _finalize_document(
    *,
    nodes: tuple[CanonicalNode, ...],
    paragraph_sources: dict[int, NormalizedText],
    original_bytes: bytes,
    cfg: PipelineConfig,
    language: DetectedLanguage,
    normalization_report: NormalizationReport,
    block_count: int,
    unsupported_parts: tuple[str, ...] = (),
    page_count: int = 0,
    ocr_candidate_pages: tuple[int, ...] = (),
    ocr_used_pages: tuple[int, ...] = (),
    ocr_failed_pages: tuple[int, ...] = (),
    ocr_skipped_pages: tuple[int, ...] = (),
    ocr_min_confidence: float | None = None,
    nested_table_rows_degraded: int = 0,
    broken_chapters: int = 0,
) -> PipelineResult:
    """Assign stable ids, tokenize the paragraph buffers, chunk sentences, and validate.

    Shared tail of every extraction path (plain text, F2-03; markdown/html, F4-01): the format
    adapters own node construction, this function owns everything downstream of it.
    """
    assigned = assign_stable_ids(nodes)
    id_by_position = [node.stable_id for node in assigned]

    tokens: list[CanonicalToken] = []
    sentence_keys: list[int] = []
    tokenization_report = TokenizationReport(
        policy_version=cfg.tokenizer.policy_version,
        token_count=0,
        sentence_count=0,
        long_token_splits=0,
    )
    sentence_offset = 0
    for position, node in enumerate(assigned):
        if not isinstance(node, ParagraphNode):
            continue  # only paragraphs carry words; headings, code, and breaks are not read
        source = paragraph_sources[position]
        node_tokens, node_report = tokenize(source, cfg.tokenizer)
        tokenization_report = replace(
            tokenization_report,
            token_count=tokenization_report.token_count + node_report.token_count,
            sentence_count=tokenization_report.sentence_count + node_report.sentence_count,
            long_token_splits=tokenization_report.long_token_splits + node_report.long_token_splits,
        )
        for ordinal, token in enumerate(node_tokens):
            tokens.append(
                CanonicalToken(
                    node_stable_id=id_by_position[position],
                    ordinal=ordinal,
                    span=SourceSpan(start=token.byte_span[0], end=token.byte_span[1]),
                    normalized_text=token.text,
                )
            )
            sentence_keys.append(sentence_offset + token.sentence_index)
        sentence_offset += node_report.sentence_count + _SENTENCE_GAP_BETWEEN_NODES

    chunk_indexes = assign_chunks(tuple(sentence_keys), cfg.tokenizer)

    document = build_canonical_document(
        language=language.tag,
        original_length=len(original_bytes),
        nodes=assigned,
        tokens=tuple(tokens),
    )

    report = PipelineReport(
        language=language,
        normalization=normalization_report,
        tokenization=tokenization_report,
        block_count=block_count,
        paragraph_count=sum(1 for node in assigned if isinstance(node, ParagraphNode)),
        page_break_count=sum(1 for node in assigned if isinstance(node, PageBreakNode)),
        unsupported_parts=unsupported_parts,
        page_count=page_count,
        ocr_candidate_pages=ocr_candidate_pages,
        ocr_used_pages=ocr_used_pages,
        ocr_failed_pages=ocr_failed_pages,
        ocr_skipped_pages=ocr_skipped_pages,
        ocr_min_confidence=ocr_min_confidence,
        nested_table_rows_degraded=nested_table_rows_degraded,
        broken_chapters=broken_chapters,
    )
    return PipelineResult(document=document, chunk_indexes=chunk_indexes, report=report)


def build_document_from_blocks(
    text: str,
    blocks: Sequence[ExtractedBlock],
    config: PipelineConfig | None = None,
    *,
    paragraph_sources: dict[int, NormalizedText] | None = None,
    unsupported_parts: tuple[str, ...] = (),
    page_count: int = 0,
    ocr_candidate_pages: tuple[int, ...] = (),
    ocr_used_pages: tuple[int, ...] = (),
    ocr_failed_pages: tuple[int, ...] = (),
    ocr_skipped_pages: tuple[int, ...] = (),
    ocr_min_confidence: float | None = None,
    nested_table_rows_degraded: int = 0,
    broken_chapters: int = 0,
) -> PipelineResult:
    """Build a validated canonical document from format-extracted blocks (package F4-01).

    The shared entry point every non-plain-text format adapter uses: it owns node validation, span
    bounds, tokenization, and the canonical document — the adapter only decides what a block *is*.
    An adapter may hand over prebuilt ``paragraph_sources`` when it tracked per-character original
    provenance itself (the HTML walker does: tags and attributes are never content, so the default
    original-slice tokenization would read them). Deterministic and total: no blocks yields a valid
    empty document, exactly like plain text.
    """
    cfg = config if config is not None else PipelineConfig()
    original_bytes = text.encode("utf-8")

    nodes, default_sources = _nodes_from_blocks(text, blocks, cfg)
    if paragraph_sources is None:
        paragraph_sources = default_sources
    language = (
        DetectedLanguage(tag=cfg.language_override, confidence="high")
        if cfg.language_override is not None
        else detect_language("\n".join(block.text for block in blocks))
    )
    # The normalization report aggregates the per-block edits the reading text absorbed; the
    # tokenization pass re-normalizes the original slice and adds no further edits of its own.
    reports = [normalize(block.text, cfg.normalization)[1] for block in blocks if block.kind == "paragraph"]
    normalization_report = NormalizationReport(
        config_version=cfg.normalization.version,
        bom_strips=sum(r.bom_strips for r in reports),
        nfc_compositions=sum(r.nfc_compositions for r in reports),
        line_break_repairs=sum(r.line_break_repairs for r in reports),
        whitespace_collapses=sum(r.whitespace_collapses for r in reports),
        dehyphenations=sum(r.dehyphenations for r in reports),
    )
    return _finalize_document(
        nodes=nodes,
        paragraph_sources=paragraph_sources,
        original_bytes=original_bytes,
        cfg=cfg,
        language=language,
        normalization_report=normalization_report,
        block_count=len(blocks),
        unsupported_parts=unsupported_parts,
        page_count=page_count,
        ocr_candidate_pages=ocr_candidate_pages,
        ocr_used_pages=ocr_used_pages,
        ocr_failed_pages=ocr_failed_pages,
        ocr_skipped_pages=ocr_skipped_pages,
        ocr_min_confidence=ocr_min_confidence,
        nested_table_rows_degraded=nested_table_rows_degraded,
        broken_chapters=broken_chapters,
    )


def build_document_from_text(text: str, config: PipelineConfig | None = None) -> PipelineResult:
    """Build a validated canonical document from plain text.

    Deterministic and total: empty or whitespace-only text yields a valid document with zero nodes
    and zero tokens. Every lossy edit is counted in the report; the original stays reachable
    through byte spans, exactly as the F2-01 model demands.
    """
    cfg = config if config is not None else PipelineConfig()
    original_bytes = text.encode("utf-8")

    normalized, normalization_report = normalize(text, cfg.normalization)
    blocks = split_blocks(normalized)

    if cfg.language_override is not None:
        language = DetectedLanguage(tag=cfg.language_override, confidence="high")
    else:
        language = detect_language(normalized.text)

    nodes: list[ParagraphNode | PageBreakNode] = []
    paragraph_blocks: list[NormalizedBlock] = []
    for block in blocks:
        if len(block.text) > MAX_NODE_TEXT_LENGTH:
            # Fail here, with a domain message, instead of a raw pydantic field error deeper in.
            raise ValueError(
                f"paragraph block exceeds the node text bound "
                f"({len(block.text)} > {MAX_NODE_TEXT_LENGTH} characters); "
                "the extractor (F2-03) owns the oversized-input decision"
            )
        original_text = original_bytes[block.byte_span[0] : block.byte_span[1]].decode("utf-8")
        ordinal = len(nodes)
        span = SourceSpan(start=block.byte_span[0], end=block.byte_span[1])
        if block.kind == "page_break":
            nodes.append(
                PageBreakNode(
                    type=NodeType.PAGE_BREAK,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_text,
                    normalized_text=block.text,
                )
            )
        else:
            paragraph_blocks.append(block)
            nodes.append(
                ParagraphNode(
                    type=NodeType.PARAGRAPH,
                    stable_id="",
                    ordinal=ordinal,
                    span=span,
                    original_text=original_text,
                    normalized_text=block.text,
                )
            )

    assigned = assign_stable_ids(tuple(nodes))
    id_by_position = [node.stable_id for node in assigned]

    tokens: list[CanonicalToken] = []
    sentence_keys: list[int] = []
    tokenization_report = TokenizationReport(
        policy_version=cfg.tokenizer.policy_version,
        token_count=0,
        sentence_count=0,
        long_token_splits=0,
    )
    sentence_offset = 0
    for position, node in enumerate(assigned):
        if not isinstance(node, ParagraphNode):
            continue  # page breaks carry no words; tokens belong to paragraphs only
        block = paragraph_blocks.pop(0)
        node_tokens, node_report = tokenize(block.normalized(), cfg.tokenizer)
        tokenization_report = replace(
            tokenization_report,
            token_count=tokenization_report.token_count + node_report.token_count,
            sentence_count=tokenization_report.sentence_count + node_report.sentence_count,
            long_token_splits=tokenization_report.long_token_splits + node_report.long_token_splits,
        )
        for ordinal, token in enumerate(node_tokens):
            tokens.append(
                CanonicalToken(
                    node_stable_id=id_by_position[position],
                    ordinal=ordinal,
                    span=SourceSpan(start=token.byte_span[0], end=token.byte_span[1]),
                    normalized_text=token.text,
                )
            )
            sentence_keys.append(sentence_offset + token.sentence_index)
        sentence_offset += node_report.sentence_count + _SENTENCE_GAP_BETWEEN_NODES

    chunk_indexes = assign_chunks(tuple(sentence_keys), cfg.tokenizer)

    document = build_canonical_document(
        language=language.tag,
        original_length=len(original_bytes),
        nodes=assigned,
        tokens=tuple(tokens),
    )

    report = PipelineReport(
        language=language,
        normalization=normalization_report,
        tokenization=tokenization_report,
        block_count=len(blocks),
        paragraph_count=sum(1 for node in assigned if isinstance(node, ParagraphNode)),
        page_break_count=sum(1 for node in assigned if isinstance(node, PageBreakNode)),
    )
    return PipelineResult(document=document, chunk_indexes=chunk_indexes, report=report)


__all__ = [
    "CANONICAL_SCHEMA_VERSION",
    "NORMALIZATION_CONFIG_VERSION",
    "TOKENIZER_POLICY_VERSION",
    "ExtractedBlock",
    "PipelineConfig",
    "PipelineReport",
    "PipelineResult",
    "build_document_from_blocks",
    "build_document_from_text",
]
