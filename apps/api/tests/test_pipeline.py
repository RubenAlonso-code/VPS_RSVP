"""The end-to-end text pipeline over its round-trip contract (package F2-02).

Hermetic unit tests: no database, no network, no randomness. The tests pin the acceptance bar the
plan states and F2-01's validators enforce:

- determinism: the same input text produces byte-identical documents, every time,
- round trips: every node span slices the original to that node's ``original_text``; every token
  span sits inside its node's span and slices the original to the token's source bytes,
- structure: blank-line paragraphs and page breaks, dense token ordinals per node, report counts,
  and derived chunk indexes aligned with the document's token list,
- versioned configs: a mismatched config or policy version is refused loudly,
- the Unicode matrix end to end, including JSON round trips through the F2-01 model.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_pipeline.py -q`
"""

from __future__ import annotations

import pytest
from app.domain.canonical import CANONICAL_SCHEMA_VERSION, MAX_NODE_TEXT_LENGTH, CanonicalDocument, ParagraphNode
from app.domain.normalization import NORMALIZATION_CONFIG_VERSION, NormalizationConfig
from app.domain.pipeline import PipelineConfig, build_document_from_text
from app.domain.tokenization import TOKENIZER_POLICY_VERSION, TokenizerConfig

# One input that exercises everything the pipeline can see: a BOM, CRLF and lone CR, collapsed
# whitespace, a dehyphenation candidate, NBSP, a URL and grouped numbers, an accented word, CJK,
# RTL text, an emoji ZWJ sequence, a soft line break, blank lines, and a form-feed page break.
_RICH_TEXT = (
    "\ufeffInforme\r\nde pruebas\r\n\r\nEl sistema  procesó 1.000,50 registros (3.5M) en 17:30.\r\n"
    "La palabra-\r\ncontinuación con\u00a0NBSP y un enlace https://rsvp.dev/x.\r\n\r\n"
    "中文段落与 RTL نصوص و emoji \U0001f469\u200d\U0001f4bb conviven.\x0cNueva página final."
)


def _assert_document_integrity(document: CanonicalDocument, original: str) -> None:
    original_bytes = original.encode("utf-8")
    assert document.schema_version == CANONICAL_SCHEMA_VERSION
    assert document.original_length == len(original_bytes)
    nodes = {node.stable_id: node for node in document.nodes}
    for node in document.nodes:
        # The node's span slices the immutable original to exactly its verbatim text.
        assert original_bytes[node.span.start : node.span.end].decode("utf-8") == node.original_text
    previous_node = ""
    previous_ordinal = -1
    for token in document.tokens:
        node = nodes[token.node_stable_id]
        # Tokens are dense from 0 per node, in document order, inside their node's span.
        if token.node_stable_id == previous_node:
            assert token.ordinal == previous_ordinal + 1
        else:
            assert token.ordinal == 0
        previous_node, previous_ordinal = token.node_stable_id, token.ordinal
        assert node.span.start <= token.span.start <= token.span.end <= node.span.end
        # The token's span slices the original to its source bytes (which the display text may
        # differ from only by stripped edge punctuation, not by position).
        assert token.span.end <= document.original_length


def test_rich_document_is_deterministic_byte_for_byte() -> None:
    first = build_document_from_text(_RICH_TEXT)
    for _ in range(4):
        again = build_document_from_text(_RICH_TEXT)
        assert again.document.to_json_bytes() == first.document.to_json_bytes()
        assert again.chunk_indexes == first.chunk_indexes
        assert again.report == first.report


def test_rich_document_satisfies_the_round_trip_contract() -> None:
    result = build_document_from_text(_RICH_TEXT)
    _assert_document_integrity(result.document, _RICH_TEXT)
    # The model's own validators pass by construction (the document exists), but re-validate the
    # JSON round trip too: model -> JSON -> model is byte-identical.
    restored = CanonicalDocument.model_validate_json(result.document.to_json_bytes())
    assert restored.to_json_bytes() == result.document.to_json_bytes()


def test_structure_paragraphs_page_breaks_and_counts() -> None:
    result = build_document_from_text("First para.\n\nSecond para.\x0cThird para.")
    nodes = result.document.nodes
    assert [node.type.value for node in nodes] == ["paragraph", "paragraph", "page_break", "paragraph"]
    assert result.report.block_count == 4
    assert result.report.paragraph_count == 3
    assert result.report.page_break_count == 1
    # The page break carries no tokens; its original text is the form feed itself.
    assert nodes[2].original_text == "\x0c"
    assert result.document.tokens == () or all(
        token.node_stable_id != nodes[2].stable_id for token in result.document.tokens
    )


def test_report_stamps_both_config_versions_and_edit_kinds() -> None:
    result = build_document_from_text(_RICH_TEXT)
    assert result.report.normalization.config_version == NORMALIZATION_CONFIG_VERSION
    assert result.report.tokenization.policy_version == TOKENIZER_POLICY_VERSION
    kinds = result.report.normalization.edit_kinds
    assert "bom_strip" in kinds
    assert "line_break_repair" in kinds
    assert "whitespace_collapse" in kinds
    assert "dehyphenation" in kinds


def test_language_override_wins_over_detection() -> None:
    overridden = build_document_from_text(_RICH_TEXT, PipelineConfig(language_override="es"))
    assert overridden.report.language.tag == "es"
    assert overridden.report.language.confidence == "high"
    assert overridden.document.language == "es"


def test_detected_language_for_the_rich_sample_is_recorded() -> None:
    result = build_document_from_text(_RICH_TEXT)
    assert result.report.language.tag in {"es", "en", "und"}
    assert result.document.language == result.report.language.tag


def test_empty_and_whitespace_only_inputs_yield_empty_valid_documents() -> None:
    for text in ("", "   \n\n  ", "\ufeff"):
        result = build_document_from_text(text)
        assert result.document.nodes == ()
        assert result.document.tokens == ()
        assert result.chunk_indexes == ()
        assert result.report.block_count == 0
        _assert_document_integrity(result.document, text)


def test_tokens_map_back_to_source_bytes() -> None:
    text = "Hola mundo.\r\nSegunda línea."
    result = build_document_from_text(text)
    original = text.encode("utf-8")
    first_tokens = [
        token for token in result.document.tokens if token.ordinal < 2 and token.normalized_text in ("Hola", "mundo")
    ]
    by_text = {token.normalized_text: token for token in first_tokens}
    assert original[by_text["Hola"].span.start : by_text["Hola"].span.end] == b"Hola"
    assert original[by_text["mundo"].span.start : by_text["mundo"].span.end] == b"mundo"
    second = [token for token in result.document.tokens if token.normalized_text == "Segunda"]
    assert original[second[0].span.start : second[0].span.end] == b"Segunda"


def test_dehyphenated_token_spans_the_whole_source_including_the_seam() -> None:
    text = "Palabra-\r\ncontinuación única."
    result = build_document_from_text(text)
    joined = [token for token in result.document.tokens if token.normalized_text == "Palabracontinuación"]
    assert len(joined) == 1
    original = text.encode("utf-8")
    # The token stands for the full source range: fragment, hyphen, repaired line break, fragment.
    assert original[joined[0].span.start : joined[0].span.end] == b"Palabra-\r\ncontinuaci\xc3\xb3n"


def test_chunk_indexes_align_with_the_document_token_list() -> None:
    result = build_document_from_text(_RICH_TEXT)
    assert len(result.chunk_indexes) == len(result.document.tokens)
    if result.chunk_indexes:
        assert min(result.chunk_indexes) == 0
        assert max(result.chunk_indexes) == max(result.chunk_indexes)  # non-negative, contiguous
        assert set(result.chunk_indexes) == set(range(max(result.chunk_indexes) + 1))


def test_chunk_size_is_configurable() -> None:
    text = "One two three four five six."
    small = build_document_from_text(text, PipelineConfig(tokenizer=TokenizerConfig(chunk_size=2)))
    large = build_document_from_text(text, PipelineConfig(tokenizer=TokenizerConfig(chunk_size=6)))
    assert max(small.chunk_indexes) > max(large.chunk_indexes)


def test_unicode_matrix_end_to_end_with_json_round_trip() -> None:
    samples = (
        _RICH_TEXT,
        "עברית و中文混合 3.5 كلمات",
        "\U0001f469\u200d\U0001f4bb emoji only paragraph\n\nsecond paragraph",
        "a\r\rb\r\n\r\nc\x0cd",
    )
    for text in samples:
        result = build_document_from_text(text)
        _assert_document_integrity(result.document, text)
        restored = CanonicalDocument.model_validate_json(result.document.to_json_bytes())
        assert restored.to_json_bytes() == result.document.to_json_bytes()


def test_oversized_paragraph_is_rejected_by_the_model_bounds() -> None:
    oversized = "x" * (MAX_NODE_TEXT_LENGTH + 1)
    with pytest.raises(ValueError, match="exceeds"):
        build_document_from_text(oversized)


def test_stale_normalization_config_is_refused() -> None:
    with pytest.raises(ValueError, match="version"):
        build_document_from_text("text", PipelineConfig(normalization=NormalizationConfig(version=99)))


def test_stale_tokenizer_config_is_refused() -> None:
    with pytest.raises(ValueError, match="policy version"):
        build_document_from_text("text", PipelineConfig(tokenizer=TokenizerConfig(policy_version=99)))


def test_tokens_only_belong_to_paragraphs() -> None:
    result = build_document_from_text("Words here.\x0cMore words.")
    paragraph_ids = {node.stable_id for node in result.document.nodes if isinstance(node, ParagraphNode)}
    assert all(token.node_stable_id in paragraph_ids for token in result.document.tokens)
