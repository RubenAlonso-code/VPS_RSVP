"""The normalization module over its transform matrix (package F2-02).

Hermetic unit tests: no database, no network, no randomness — every input is a fixed literal, so a
failure names an exact input. The tests pin:

- the provenance contract: every output character maps to a valid, non-overlapping original byte
  range that decodes back to source material (the property tokenization depends on),
- whole-string NFC equivalence of the per-segment composition (including Hangul jamo, width-changing
  singletons, combining marks, emoji ZWJ, CJK, and RTL inputs),
- the exact behavior of every lossy transform (BOM, line breaks, whitespace, dehyphenation) with
  its edit count, and the accept/reject matrix for conservative dehyphenation,
- paragraph inference and page-break splitting, config-version pinning, and determinism.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_normalization.py -q`
"""

from __future__ import annotations

import unicodedata

import pytest
from app.domain.normalization import (
    NORMALIZATION_CONFIG_VERSION,
    NormalizationConfig,
    NormalizedText,
    normalize,
    split_blocks,
)

# Inputs that stress NFC composition specifically: precomposed and decomposed accents, Hangul jamo,
# a width-changing singleton (ANGSTROM SIGN -> A WITH RING), combining runs, CJK, RTL, an emoji ZWJ
# sequence. Run with only NFC enabled, so the whole-string equivalence can be asserted exactly.
_NFC_BATTERY = (
    "",
    "decomposed e\u0301x and a\u0308",
    "\u212b is three bytes, \u00c5 is two",
    "\u1100\u1161\u11a8 hangul jamo compose",
    "한국어文本 without kana".replace("文本", "텍스트"),
    "中文文本 ideographs stay",
    "עברית right to left",
    "\U0001f469\u200d\U0001f4bb emoji zwj sequence",
    "\u1e0b\u0323\u0307 multiple combining marks",
    "\u0f77 tibetan vowel sign",
    "\u0645\u0631\u062d\u0628\u0627 arabic greetings",
    "\u33a0 square pasi",  # compatibility composition must NOT apply (NFC keeps it)
)

# Inputs that stress every transform at once: CRLF/CR/LF mixes, a BOM, NBSP, tabs, and a
# dehyphenation candidate. Fixed literals — a failure names its input.
_UNICODE_MATRIX = (
    "",
    "plain ascii text",
    "windows\r\nlines\rand old mac\ndone",
    "\ufeffbom at the start",
    "bom in the \ufeff middle stays",
    "nbsp\u00a0joins and  tabs\tcollapse",
    "pa-\nlabra joins at the seam",
    "mixed 中文 and latin 3.5 1.000,50",
    "decomposed e\u0301 with windows\r\nlines",
)


def assert_provenance_holds(normalized: NormalizedText, original: str) -> None:
    """The property tokenization depends on: every character's byte range decodes to source material."""
    original_bytes = original.encode("utf-8")
    assert len(normalized.text) == len(normalized.byte_starts) == len(normalized.byte_ends)
    previous_end = 0
    for index, (start, end) in enumerate(zip(normalized.byte_starts, normalized.byte_ends, strict=True)):
        assert previous_end <= start <= end <= len(original_bytes)
        decoded = original_bytes[start:end].decode("utf-8")
        assert decoded, f"character {index} maps to an empty byte range"
        previous_end = end


@pytest.mark.parametrize("text", _NFC_BATTERY)
def test_nfc_only_matches_whole_string_nfc(text: str) -> None:
    config = NormalizationConfig(
        strip_bom=False, repair_line_breaks=False, collapse_whitespace=False, dehyphenate=False
    )
    normalized, _report = normalize(text, config)
    assert normalized.text == unicodedata.normalize("NFC", text)


@pytest.mark.parametrize("text", _UNICODE_MATRIX)
def test_normalize_provenance_holds_and_is_deterministic(text: str) -> None:
    normalized, report = normalize(text)
    assert_provenance_holds(normalized, text)
    assert report.config_version == NORMALIZATION_CONFIG_VERSION
    second, second_report = normalize(text)
    assert (normalized.text, normalized.byte_starts, normalized.byte_ends) == (
        second.text,
        second.byte_starts,
        second.byte_ends,
    )
    assert report == second_report


@pytest.mark.parametrize("text", _UNICODE_MATRIX)
def test_normalize_is_deterministic(text: str) -> None:
    first, first_report = normalize(text)
    second, second_report = normalize(text)
    assert first == second
    assert first_report == second_report


def test_empty_text_produces_empty_result() -> None:
    normalized, report = normalize("")
    assert normalized.text == ""
    assert normalized.byte_starts == ()
    assert normalized.byte_ends == ()
    assert normalized.original_byte_length == 0
    assert report.edit_kinds == ()
    assert split_blocks(normalized) == ()


def test_crlf_and_lone_cr_become_lf_with_byte_provenance() -> None:
    normalized, report = normalize("a\r\nb\rc")
    assert normalized.text == "a\nb\nc"
    assert report.line_break_repairs == 2
    # The LF produced from CRLF maps to both source bytes; the one from lone CR maps to its CR.
    crlf_lf_range = (normalized.byte_starts[1], normalized.byte_ends[1])
    cr_range = (normalized.byte_starts[3], normalized.byte_ends[3])
    assert b"a\r\nb\rc"[crlf_lf_range[0] : crlf_lf_range[1]] == b"\r\n"
    assert b"a\r\nb\rc"[cr_range[0] : cr_range[1]] == b"\r"


def test_bom_is_stripped_and_recorded_once() -> None:
    normalized, report = normalize("\ufeffhola")
    assert normalized.text == "hola"
    assert report.bom_strips == 1
    assert report.edit_kinds == ("bom_strip",)
    # The BOM is consumed, so the first output character maps to the bytes of "h".
    assert "\ufeffhola".encode("utf-8")[normalized.byte_starts[0] : normalized.byte_ends[0]] == b"h"


def test_mid_text_bom_is_content_not_mark() -> None:
    normalized, _report = normalize("bom in the \ufeff middle stays")
    assert normalized.text == "bom in the \ufeff middle stays"
    assert normalized.text.index("\ufeff") == 11


def test_nfc_composition_maps_to_source_bytes() -> None:
    normalized, report = normalize("e\u0301x")
    assert normalized.text == "éx"
    assert report.nfc_compositions == 1
    original = "e\u0301x".encode("utf-8")
    composed_range = (normalized.byte_starts[0], normalized.byte_ends[0])
    assert original[composed_range[0] : composed_range[1]] == b"e\xcc\x81"
    # The following character keeps its own exact byte range.
    assert original[normalized.byte_starts[1] : normalized.byte_ends[1]] == b"x"


def test_width_changing_singleton_keeps_downstream_offsets_correct() -> None:
    # U+212B (3 bytes) composes to U+00C5 (2 bytes) one-to-one in codepoints; the cursor must follow
    # input widths, or every downstream offset would drift.
    original = "\u212bB"
    normalized, report = normalize(original)
    assert normalized.text == "\u00c5B"
    assert report.nfc_compositions == 1
    raw = original.encode("utf-8")
    assert raw[normalized.byte_starts[1] : normalized.byte_ends[1]] == b"B"


def test_hangul_jamo_composition_maps_to_whole_run() -> None:
    original = "\u1100\u1161\u11a8"
    normalized, report = normalize(original)
    assert normalized.text == "\uac01"
    assert report.nfc_compositions == 1
    start, end = normalized.byte_starts[0], normalized.byte_ends[0]
    assert original.encode("utf-8")[start:end] == "\u1100\u1161\u11a8".encode("utf-8")


def test_whitespace_collapse_runs_map_to_their_source() -> None:
    normalized, report = normalize("a  b\t\ta\u00a0c")
    assert normalized.text == "a b a c"
    assert report.whitespace_collapses == 3
    original = "a  b\t\ta\u00a0c".encode("utf-8")
    # The space produced from the double-space run maps to both source bytes.
    assert original[normalized.byte_starts[1] : normalized.byte_ends[1]] == b"  "
    assert original[normalized.byte_starts[3] : normalized.byte_ends[3]] == b"\t\t"


def test_whitespace_before_line_breaks_and_end_is_dropped() -> None:
    normalized, report = normalize("a  \nb  ")
    assert normalized.text == "a\nb"
    assert report.whitespace_collapses == 2  # the dropped runs are counted too


def test_dehyphenation_joins_lowercase_seams_only() -> None:
    normalized, report = normalize("pa-\nlabra")
    assert normalized.text == "palabra"
    assert report.dehyphenations == 1
    # The joined token's provenance covers the whole source, hyphen and newline included.
    original = b"pa-\nlabra"
    assert original[normalized.byte_starts[0] : normalized.byte_ends[-1]] == b"pa-\nlabra"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PA-\nLABRA", "PA-\nLABRA"),  # capitals at the seam: unsure, keep as-is
        ("2-\n3", "2-\n3"),  # digits at the seam
        ("a-\nZ", "a-\nZ"),  # capital continuation
        ("well-known", "well-known"),  # hyphen without a line break is never touched
        ("- \nword", "-\nword"),  # no left fragment: the hyphen has nothing to join
        ("word-\n", "word-\n"),  # no right fragment
        ("co-\noperation", "cooperation"),  # lowercase-lowercase: join
    ],
)
def test_dehyphenation_accept_reject_matrix(text: str, expected: str) -> None:
    normalized, _report = normalize(text)
    assert normalized.text == expected


def test_dehyphenation_sees_the_text_after_whitespace_collapse() -> None:
    # The collapse drops the spaces before the newline first, so the dehyphenator sees "-\n".
    normalized, report = normalize("abc-  \ndef")
    assert normalized.text == "abcdef"
    assert report.dehyphenations == 1


def test_paragraph_inference_and_page_breaks() -> None:
    normalized, _report = normalize("first para\nsecond line\n\nsecond para\n\n\nthird para\x0cfourth para")
    blocks = split_blocks(normalized)
    assert [block.kind for block in blocks] == ["paragraph", "paragraph", "paragraph", "page_break", "paragraph"]
    assert [block.text for block in blocks] == [
        "first para\nsecond line",
        "second para",
        "third para",
        "\x0c",
        "fourth para",
    ]
    original = b"first para\nsecond line\n\nsecond para\n\n\nthird para\x0cfourth para"
    for block in blocks:
        assert original[block.byte_span[0] : block.byte_span[1]].decode("utf-8") == block.text


def test_soft_line_breaks_do_not_split_paragraphs() -> None:
    normalized, _ = normalize("one\ntwo")
    blocks = split_blocks(normalized)
    assert len(blocks) == 1
    assert blocks[0].text == "one\ntwo"


def test_blank_line_with_spaces_still_splits() -> None:
    normalized, _ = normalize("above\n  \nbelow")
    blocks = split_blocks(normalized)
    assert [block.text for block in blocks] == ["above", "below"]


def test_leading_collapsed_whitespace_is_stripped_from_blocks_but_provenance_stays() -> None:
    text = "\n\n   indented"
    normalized, _ = normalize(text)
    blocks = split_blocks(normalized)
    assert len(blocks) == 1
    assert blocks[0].text == "indented"
    # The block span still covers the stripped leading run, in the original byte space.
    original = text.encode("utf-8")
    assert original[blocks[0].byte_span[0] : blocks[0].byte_span[1]].decode("utf-8") == "   indented"


def test_disabled_transforms_leave_text_unchanged() -> None:
    text = "\ufeffa\r\nb  c"
    config = NormalizationConfig(
        strip_bom=False, apply_nfc=False, repair_line_breaks=False, collapse_whitespace=False, dehyphenate=False
    )
    normalized, report = normalize(text, config)
    assert normalized.text == text
    assert report.edit_kinds == ()
    assert_provenance_holds(normalized, text)


def test_config_version_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="version"):
        NormalizationConfig(version=NORMALIZATION_CONFIG_VERSION + 1)


def test_normalized_text_invariants_are_enforced() -> None:
    with pytest.raises(ValueError, match="same length"):
        NormalizedText(text="ab", byte_starts=(0,), byte_ends=(1, 2), original_byte_length=2)
    with pytest.raises(ValueError, match="order or out of bounds"):
        NormalizedText(text="ab", byte_starts=(1, 0), byte_ends=(1, 2), original_byte_length=2)
    with pytest.raises(ValueError, match="order or out of bounds"):
        NormalizedText(text="ab", byte_starts=(0, 2), byte_ends=(3, 4), original_byte_length=4)


def test_slice_byte_span_rejects_empty_ranges() -> None:
    normalized, _ = normalize("abc")
    with pytest.raises(ValueError, match="non-empty"):
        normalized.slice_byte_span(1, 1)
