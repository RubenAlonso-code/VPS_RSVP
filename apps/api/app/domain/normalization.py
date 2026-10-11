"""Deterministic text normalization with byte-level provenance (package F2-02).

Pure domain: no I/O, no clock, no randomness, no adapter imports. The exact same input text always
produces the exact same result — pinned by tests, not by convention.

The central design decision is **provenance tracking through every lossy transform**. The canonical
model (F2-01) stores UTF-8 byte offsets into the immutable original for every node and token, but
the tokenizer runs on *normalized* text, where whitespace collapsed and line breaks were repaired.
So every transform here rewrites a small provenance buffer — output codepoints, each mapped to the
input byte range it was produced from — instead of a plain string. Downstream (tokenization.py)
maps token boundaries through that buffer back into original byte space, which is the only space
the F2-01 validators accept.

Transforms, in application order (the order matters and is part of the versioned contract):

1. **BOM strip** — a leading U+FEFF is a byte-order mark, not content. Recorded, not silent.
2. **NFC composition** — Unicode normalization form C, applied per *composition segment* (a
   starter plus its combining marks, with Hangul jamo runs grouped the same way) so the result
   equals ``unicodedata.normalize("NFC", text)`` for the whole string while every output character
   keeps a mapping to the input bytes it came from. Whole-string NFC would make provenance mapping
   impossible; per-segment NFC is equivalent because composition never crosses segment boundaries
   (``NFC(AB) == NFC(A) + NFC(B)`` when ``A`` and ``B`` are separate segments).
3. **Line-break repair** — CRLF and lone CR become LF. The produced LF maps to the consumed source
   bytes (one or two of them), so token spans never point at a byte that no longer exists.
4. **Whitespace collapse** — runs of space, tab, and NBSP collapse to a single space (mapped to
   the whole run), and collapsible whitespace directly before a line break or at the end of the
   text is dropped. Lossy by design; the original stays reachable through spans, and the edit is
   counted in the report.
5. **Conservative dehyphenation** — ``word-\\ncontinuation`` joins only when both seam characters
   are lowercase letters (so no digits, symbols, or capitals at the seam, and both fragments are
   non-empty by construction). When unsure, the hyphen and the line break stay. A wrong join is
   worse than an unprettified line break.

What is deliberately *not* here: smart-quote folding, ellipsis folding, ligature expansion, and
paragraph-level Markdown interpretation (the TXT extractor, F2-03, owns structure). Every addition
to that list is a config-version bump, never a silent behavior change.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from typing import Literal

# The configuration contract version. A pipeline result records which config version produced it;
# rebuilding a document with a different version is a deliberate decision (F2-03's repair path),
# never an accident of calling with fresh defaults.
NORMALIZATION_CONFIG_VERSION = 1

# Characters the whitespace-collapse transform treats as collapsible. NBSP is included deliberately
# (it is a space in prose); U+2000..U+200A and other exotic spaces are not — folding them is a
# content decision this version does not take.
_COLLAPSIBLE = "\t \u00a0"

_HANGUL_L = range(0x1100, 0x1160)
_HANGUL_V = range(0x1160, 0x11A8)
_HANGUL_T = range(0x11A8, 0x1200)

EditKind = Literal["bom_strip", "nfc_composition", "line_break_repair", "whitespace_collapse", "dehyphenation"]

_EDIT_KINDS: tuple[EditKind, ...] = (
    "bom_strip",
    "nfc_composition",
    "line_break_repair",
    "whitespace_collapse",
    "dehyphenation",
)

BlockKind = Literal["paragraph", "page_break"]


@dataclass(frozen=True, slots=True)
class NormalizationConfig:
    """The versioned normalization contract.

    ``version`` must equal :data:`NORMALIZATION_CONFIG_VERSION`; the constructor rejects anything
    else so a stale config cannot flow through silently. The flags exist so the repair path (F2-03)
    can re-run a document with the exact transform set that produced it — flipping a flag is a
    version bump, and the version check is what enforces that pairing.
    """

    version: int = NORMALIZATION_CONFIG_VERSION
    strip_bom: bool = True
    apply_nfc: bool = True
    repair_line_breaks: bool = True
    collapse_whitespace: bool = True
    dehyphenate: bool = True

    def __post_init__(self) -> None:
        if self.version != NORMALIZATION_CONFIG_VERSION:
            raise ValueError(
                f"normalization config declares version {self.version}; "
                f"this module implements version {NORMALIZATION_CONFIG_VERSION} only"
            )


@dataclass(frozen=True, slots=True)
class NormalizationReport:
    """What the normalizer did, counted by kind.

    Counts are per edit operation (a collapsed run of four spaces is one edit). ``edit_kinds`` lists
    only the kinds actually applied, in canonical order — provenance for the lossy transforms
    without new schema surface.
    """

    config_version: int
    bom_strips: int = 0
    nfc_compositions: int = 0
    line_break_repairs: int = 0
    whitespace_collapses: int = 0
    dehyphenations: int = 0

    @property
    def edit_kinds(self) -> tuple[EditKind, ...]:
        counts: dict[EditKind, int] = {
            "bom_strip": self.bom_strips,
            "nfc_composition": self.nfc_compositions,
            "line_break_repair": self.line_break_repairs,
            "whitespace_collapse": self.whitespace_collapses,
            "dehyphenation": self.dehyphenations,
        }
        return tuple(kind for kind in _EDIT_KINDS if counts[kind] > 0)


@dataclass(frozen=True, slots=True)
class NormalizedText:
    """Normalized text plus, for every codepoint, the original byte range it was produced from.

    Invariants (checked on construction, so no caller can hold a corrupt buffer): the three
    sequences share one length; ``0 <= byte_starts[i] <= byte_ends[i] <= original_byte_length``;
    ranges are non-overlapping and non-decreasing. When one output character stands for several
    input characters (a collapsed run, a composed pair, a repaired CRLF), its range covers
    everything it consumed — slicing the original bytes by any character's range yields exactly the
    source material that character stands for.
    """

    text: str
    byte_starts: tuple[int, ...]
    byte_ends: tuple[int, ...]
    original_byte_length: int

    def __post_init__(self) -> None:
        if not (len(self.text) == len(self.byte_starts) == len(self.byte_ends)):
            raise ValueError("normalized text, byte starts, and byte ends must have the same length")
        previous_end = 0
        for index, (start, end) in enumerate(zip(self.byte_starts, self.byte_ends, strict=True)):
            if not (previous_end <= start <= end <= self.original_byte_length):
                raise ValueError(f"provenance ranges out of order or out of bounds at character {index}")
            previous_end = end

    def slice_byte_span(self, char_start: int, char_end: int) -> tuple[int, int]:
        """Return the original byte span covered by output characters ``[char_start, char_end)``."""
        if char_start >= char_end:
            raise ValueError("character range must be non-empty")
        return self.byte_starts[char_start], self.byte_ends[char_end - 1]


@dataclass(frozen=True, slots=True)
class NormalizedBlock:
    """One paragraph-shaped block of the normalized text, with its own provenance slice.

    ``kind`` distinguishes prose blocks from explicit page breaks (a form feed is a block of its
    own). ``text`` and the two offset arrays describe only this block's characters; ``byte_span`` is
    the block's total original byte span — exactly what the pipeline stamps into the node's
    ``SourceSpan``.
    """

    kind: BlockKind
    text: str
    byte_starts: tuple[int, ...]
    byte_ends: tuple[int, ...]
    byte_span: tuple[int, int]

    def normalized(self) -> NormalizedText:
        """Return the block as a standalone provenance buffer (original length = block end)."""
        return NormalizedText(
            text=self.text,
            byte_starts=self.byte_starts,
            byte_ends=self.byte_ends,
            original_byte_length=self.byte_span[1],
        )


@dataclass(slots=True)
class _Buffer:
    """The mutable provenance buffer the transforms rewrite.

    ``chars`` holds output codepoints; ``starts``/``ends`` hold, per output codepoint, the original
    UTF-8 byte range it was produced from. ``cursor`` is the next original byte offset to consume.
    """

    chars: list[str]
    starts: list[int]
    ends: list[int]
    cursor: int

    def append(self, char: str, start: int, end: int) -> None:
        self.chars.append(char)
        self.starts.append(start)
        self.ends.append(end)


def _provenance(text: str, cursor: int) -> _Buffer:
    """Return a buffer holding ``text`` with per-codepoint byte offsets, starting at ``cursor``."""
    buffer = _Buffer(chars=[], starts=[], ends=[], cursor=cursor)
    offset = cursor
    for char in text:
        width = len(char.encode("utf-8"))
        buffer.append(char, offset, offset + width)
        offset += width
    buffer.cursor = offset
    return buffer


def _composition_segments(text: str) -> list[str]:
    """Split text into composition segments; NFC per segment equals whole-string NFC.

    A segment is a starter (combining class 0, not a Hangul jamo) plus the combining marks that
    follow it, or a maximal run of Hangul jamo (L+V+T composition happens between characters of
    combining class 0, so jamo runs get the same treatment). A leading combining mark (no starter
    before it) forms a segment on its own.
    """
    segments: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if _is_hangul_jamo(char):
            end = index + 1
            while end < length and _is_hangul_jamo(text[end]):
                end += 1
            segments.append(text[index:end])
            index = end
            continue
        end = index + 1
        if unicodedata.combining(char) == 0:
            while end < length and unicodedata.combining(text[end]) != 0:
                end += 1
        segments.append(text[index:end])
        index = end
    return segments


def _is_hangul_jamo(char: str) -> bool:
    code = ord(char)
    return code in _HANGUL_L or code in _HANGUL_V or code in _HANGUL_T


def normalize(text: str, config: NormalizationConfig | None = None) -> tuple[NormalizedText, NormalizationReport]:
    """Normalize ``text`` and return the provenance-tracked result with its edit report.

    Deterministic and total over any input (empty text included). The report counts one edit per
    applied operation, so a caller can prove exactly which lossy transforms touched the content.
    """
    cfg = config if config is not None else NormalizationConfig()
    report = NormalizationReport(config_version=cfg.version)

    # 1. BOM strip: a leading U+FEFF is metadata, not content.
    work = text
    cursor = 0
    if cfg.strip_bom and work.startswith("\ufeff"):
        work = work[1:]
        cursor = len("\ufeff".encode("utf-8"))
        report = replace(report, bom_strips=report.bom_strips + 1)

    # 2. NFC composition, per composition segment. When a segment's length is unchanged the mapping
    # is one-to-one on the *input* byte ranges (output widths may differ from input widths, so the
    # cursor always advances by input widths). When composition merges characters, every output
    # character of the segment maps to the whole segment's byte range.
    if work:
        if cfg.apply_nfc:
            buffer = _Buffer(chars=[], starts=[], ends=[], cursor=cursor)
            for segment in _composition_segments(work):
                normalized_segment = unicodedata.normalize("NFC", segment)
                if normalized_segment != segment:
                    report = replace(report, nfc_compositions=report.nfc_compositions + 1)
                if len(normalized_segment) == len(segment):
                    segment_buffer = _provenance(segment, buffer.cursor)
                    for position, char in enumerate(normalized_segment):
                        buffer.append(char, segment_buffer.starts[position], segment_buffer.ends[position])
                    buffer.cursor = segment_buffer.ends[-1]
                else:
                    segment_start = buffer.cursor
                    segment_end = segment_start + len(segment.encode("utf-8"))
                    for char in normalized_segment:
                        buffer.append(char, segment_start, segment_end)
                    buffer.cursor = segment_end
            work = "".join(buffer.chars)
            provenance = buffer
        else:
            provenance = _provenance(work, cursor)
    else:
        provenance = _Buffer(chars=[], starts=[], ends=[], cursor=cursor)

    # 3. Line-break repair: CRLF -> LF (the produced LF consumes both source bytes), lone CR -> LF.
    if cfg.repair_line_breaks:
        rebuilt = _Buffer(chars=[], starts=[], ends=[], cursor=provenance.cursor)
        index = 0
        count = len(provenance.chars)
        while index < count:
            if provenance.chars[index] == "\r":
                span_start = provenance.starts[index]
                span_end = provenance.ends[index]
                if index + 1 < count and provenance.chars[index + 1] == "\n":
                    span_end = provenance.ends[index + 1]
                    index += 1
                rebuilt.append("\n", span_start, span_end)
                report = replace(report, line_break_repairs=report.line_break_repairs + 1)
            else:
                rebuilt.append(provenance.chars[index], provenance.starts[index], provenance.ends[index])
            index += 1
        provenance = rebuilt

    # 4. Whitespace collapse: runs of collapsible characters become one space (mapped to the whole
    # run); collapsible whitespace before a line break or at the end of the text is dropped.
    if cfg.collapse_whitespace:
        rebuilt = _Buffer(chars=[], starts=[], ends=[], cursor=provenance.cursor)
        index = 0
        count = len(provenance.chars)
        while index < count:
            if provenance.chars[index] in _COLLAPSIBLE:
                run_end = index
                while run_end < count and provenance.chars[run_end] in _COLLAPSIBLE:
                    run_end += 1
                next_char = provenance.chars[run_end] if run_end < count else ""
                if next_char not in ("", "\n"):
                    rebuilt.append(" ", provenance.starts[index], provenance.ends[run_end - 1])
                report = replace(report, whitespace_collapses=report.whitespace_collapses + 1)
                index = run_end
                continue
            rebuilt.append(provenance.chars[index], provenance.starts[index], provenance.ends[index])
            index += 1
        provenance = rebuilt

    # 5. Conservative dehyphenation: "abc-\ndef" joins only when both seam characters are lowercase
    # letters. The hyphen and the newline both vanish; surrounding characters keep their own spans.
    if cfg.dehyphenate:
        rebuilt = _Buffer(chars=[], starts=[], ends=[], cursor=provenance.cursor)
        index = 0
        count = len(provenance.chars)
        while index < count:
            if (
                provenance.chars[index] == "-"
                and index > 0
                and index + 2 < count
                and provenance.chars[index + 1] == "\n"
                and provenance.chars[index - 1].islower()
                and provenance.chars[index + 2].islower()
            ):
                report = replace(report, dehyphenations=report.dehyphenations + 1)
                index += 2  # drop "-" and the newline; the fragments join directly
                continue
            rebuilt.append(provenance.chars[index], provenance.starts[index], provenance.ends[index])
            index += 1
        provenance = rebuilt

    normalized = NormalizedText(
        text="".join(provenance.chars),
        byte_starts=tuple(provenance.starts),
        byte_ends=tuple(provenance.ends),
        original_byte_length=len(text.encode("utf-8")),
    )
    return normalized, report


def split_blocks(normalized: NormalizedText) -> tuple[NormalizedBlock, ...]:
    """Split normalized text into paragraph blocks and page breaks.

    Blocks separate on a blank line (two or more consecutive newlines); a form feed becomes its own
    ``page_break`` block. A single newline is a soft line break inside a paragraph and does not
    split. Leading collapsible-whitespace spaces are stripped from block starts (they map back to
    the original runs, so nothing is unprovenance-able); separators produce no empty blocks.
    """
    blocks: list[NormalizedBlock] = []

    def add_block(start: int, end: int, kind: BlockKind) -> None:
        block = _make_block(normalized, start, end, kind)
        if block.text:  # an all-whitespace paragraph is nothing; page breaks always carry \x0c
            blocks.append(block)

    text = normalized.text
    length = len(text)
    block_start = 0
    index = 0
    while index < length:
        char = text[index]
        if char == "\x0c":
            if index > block_start:
                add_block(block_start, index, "paragraph")
            add_block(index, index + 1, "page_break")
            index += 1
            block_start = index
            continue
        if char == "\n":
            newline_run_end = index
            while newline_run_end < length and text[newline_run_end] == "\n":
                newline_run_end += 1
            if newline_run_end - index >= 2:
                if index > block_start:
                    add_block(block_start, index, "paragraph")
                index = newline_run_end
                block_start = index
                continue
            index = newline_run_end
            continue
        index += 1
    if length > block_start:
        add_block(block_start, length, "paragraph")
    return tuple(blocks)


def _make_block(normalized: NormalizedText, char_start: int, char_end: int, kind: BlockKind) -> NormalizedBlock:
    """Build one block: display text and offsets skip leading collapsed whitespace, but the block's
    byte span covers the full original range — including the stripped run — so the bytes stay
    reachable through the node's span and the node's ``original_text`` stays verbatim."""
    text_start = char_start
    while text_start < char_end and normalized.text[text_start] == " ":
        text_start += 1
    block_text = normalized.text[text_start:char_end]
    block_starts = normalized.byte_starts[text_start:char_end]
    block_ends = normalized.byte_ends[text_start:char_end]
    return NormalizedBlock(
        kind=kind,
        text=block_text,
        byte_starts=tuple(block_starts),
        byte_ends=tuple(block_ends),
        byte_span=(normalized.byte_starts[char_start], block_ends[-1]),
    )
