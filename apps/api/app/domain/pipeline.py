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

from dataclasses import dataclass, field, replace

from app.domain.canonical import (
    CANONICAL_SCHEMA_VERSION,
    MAX_NODE_TEXT_LENGTH,
    CanonicalDocument,
    CanonicalToken,
    NodeType,
    PageBreakNode,
    ParagraphNode,
    SourceSpan,
    assign_stable_ids,
    build_canonical_document,
)
from app.domain.normalization import (
    NORMALIZATION_CONFIG_VERSION,
    NormalizationConfig,
    NormalizationReport,
    NormalizedBlock,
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


@dataclass(frozen=True, slots=True)
class PipelineResult:
    """The validated document, its derived chunk indexes, and the report of how it was produced.

    ``chunk_indexes`` has exactly one entry per ``document.tokens`` entry (document order).
    """

    document: CanonicalDocument
    chunk_indexes: tuple[int, ...]
    report: PipelineReport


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
    "PipelineConfig",
    "PipelineReport",
    "PipelineResult",
    "build_document_from_text",
]
