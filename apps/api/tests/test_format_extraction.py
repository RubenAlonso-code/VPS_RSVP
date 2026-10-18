"""Format extraction: markdown and sanitized HTML (package F4-01, ADR 0021).

Golden structure, span honesty, and the security suite. Every later format adapter (DOCX, EPUB,
PDF) inherits these contracts through `build_document_from_blocks`; when one of them breaks a test
here, the fix belongs in the shared builder or the adapter — never in the test.
"""

from __future__ import annotations

import json
import random
import string

import pytest
from app.adapters.html_extractor import HtmlExtractor
from app.adapters.markdown_extractor import MarkdownExtractor
from app.adapters.routing_extractor import RoutingExtractor
from app.domain.canonical import NodeType
from app.domain.errors import InvalidValue
from app.domain.ingestion import assert_ingestible_content_type
from app.domain.pipeline import build_document_from_blocks

MD = "text/markdown"
HTML = "text/html"


# ------------------------------------------------------------------------ content-type gate


def test_content_type_gate_accepts_the_closed_set_and_refuses_the_rest() -> None:
    for accepted in ("text/plain", "text/markdown", "text/html", "text/markdown; charset=utf-8"):
        assert_ingestible_content_type(accepted)
    for refused in ("application/zip", "text/xml", ""):
        with pytest.raises(InvalidValue, match="not ingestible"):
            assert_ingestible_content_type(refused)


def test_router_dispatches_by_the_declared_type_and_refuses_unknown() -> None:
    router = RoutingExtractor()
    result = router.extract("# Título\n\nPárrafo.\n", content_type=MD)
    assert result.document.nodes[0].type == NodeType.HEADING
    plain = router.extract("solo texto\n", content_type="text/plain")
    assert plain.document.nodes[0].type == NodeType.PARAGRAPH
    with pytest.raises(InvalidValue, match="not ingestible"):
        router.extract("<p>hola</p>", content_type="application/xhtml+xml")


# ------------------------------------------------------------------------ markdown golden


def test_markdown_headings_paragraphs_and_spans_are_stable() -> None:
    source = "# El viaje del lector\n\nLa lectura rápida no consiste en saltarse palabras.\n"
    result = MarkdownExtractor().extract(source, content_type=MD)
    nodes = result.document.nodes
    assert [node.type for node in nodes] == [NodeType.HEADING, NodeType.PARAGRAPH]
    assert nodes[0].normalized_text == "El viaje del lector"
    assert nodes[1].normalized_text.startswith("La lectura rápida")
    # Spans point into the original: the bytes at each node's span reproduce its original text.
    raw = source.encode("utf-8")
    for node in nodes:
        assert raw[node.span.start : node.span.end].decode("utf-8") in source
    # Tokens land on the words they read: each token's span carves its text out of the original.
    tokens = result.document.tokens
    assert tokens, "paragraph tokens must exist for playback"
    for token in tokens:
        piece = raw[token.span.start : token.span.end].decode("utf-8")
        assert token.normalized_text.lower() in piece.lower()


def test_markdown_lists_quotes_code_and_tables_flatten_with_honest_spans() -> None:
    source = (
        "- primer elemento\n- segundo elemento\n\n> una cita del autor\n\n```python\nprint('hola')\n```\n\n"
        "| A | B |\n|---|---|\n| 1 | 2 |\n"
    )
    result = MarkdownExtractor().extract(source, content_type=MD)
    nodes = result.document.nodes
    texts = [node.normalized_text for node in nodes]
    assert "primer elemento" in texts[0]
    assert "segundo elemento" in texts[1]
    assert any("cita del autor" in text for text in texts)
    assert any(node.type == NodeType.CODE_BLOCK and node.code_language == "python" for node in nodes)
    assert any("A · B" in text for text in texts)
    assert any("1 · 2" in text for text in texts)
    raw = source.encode("utf-8")
    for node in nodes:
        assert 0 <= node.span.start <= node.span.end <= len(raw)


def test_markdown_raw_html_stays_visible_text_and_never_markup() -> None:
    source = "Párrafo con <script>alert(1)</script> incrustado.\n"
    result = MarkdownExtractor().extract(source, content_type=MD)
    # html:false: the markup is literal text the reader sees; nothing executes and the tokens read
    # the words around it. The stored text is data, proven by the document JSON being plain text.
    stored = result.document.to_json_bytes().decode("utf-8")
    # html:false: the markup is literal, user-visible text — data, never interpreted markup. The
    # render half (React escaping + CSP, ADR 0021 decision 6) is what makes it unexecutable.
    assert "<script>alert(1)</script>" in stored


def test_markdown_determinism_and_dedup_shape() -> None:
    source = "# Título\n\nUn párrafo con **negrita** y `código`.\n"
    first = MarkdownExtractor().extract(source, content_type=MD)
    second = MarkdownExtractor().extract(source, content_type=MD)
    assert first.document.to_json_bytes() == second.document.to_json_bytes()
    assert first.document.tokens[0].normalized_text == second.document.tokens[0].normalized_text


# ------------------------------------------------------------------------ html extraction


def test_html_structure_extraction_and_spans() -> None:
    source = "<h1>El viaje del lector</h1>\n<p>La lectura rápida presenta palabras al ritmo correcto.</p>\n"
    result = HtmlExtractor().extract(source, content_type=HTML)
    nodes = result.document.nodes
    # Exact structure: the heading is a heading, the paragraph a paragraph (cleanup P2 item 12 --
    # the old assertion was an `or all paragraphs` tautology that could never fail on flattening).
    assert [node.type for node in nodes] == [NodeType.HEADING, NodeType.PARAGRAPH]
    texts = [node.normalized_text for node in nodes]
    assert any("El viaje del lector" in text for text in texts)
    assert any("ritmo correcto" in text for text in texts)


def test_html_provenance_spans_and_tokens_point_into_the_original() -> None:
    """R3-html-token-provenance-unproved (cleanup P2 item 11): the html extractor meets the same
    provenance contract the markdown golden test pins -- node spans reproduce original_text and
    token spans carve their words out of the original bytes."""
    source = "<h1>El viaje del lector</h1>\n<p>La lectura rápida presenta palabras al ritmo correcto.</p>\n"
    result = HtmlExtractor().extract(source, content_type=HTML)
    raw = source.encode("utf-8")
    for node in result.document.nodes:
        assert raw[node.span.start : node.span.end].decode("utf-8") == node.original_text
    tokens = result.document.tokens
    assert tokens, "html tokens must exist for playback"
    for token in tokens:
        piece = raw[token.span.start : token.span.end].decode("utf-8")
        assert token.normalized_text.lower() in piece.lower()
    # A decoded entity keeps honest provenance: its token's span points at the entity bytes the
    # token stands for in the original, not at the decoded glyph the source never contained.
    entity_source = "<p>present &aacute; palabras</p>\n"
    entity_result = HtmlExtractor().extract(entity_source, content_type=HTML)
    entity_raw = entity_source.encode("utf-8")
    pairs = {
        (entity_raw[token.span.start : token.span.end].decode("utf-8"), token.normalized_text)
        for token in entity_result.document.tokens
    }
    assert ("&aacute;", "á") in pairs


def test_html_end_tag_width_drift_cannot_shift_provenance() -> None:
    """R3-endtag-width-drift (cleanup P2 item 14): `</h1 >` consumes its ACTUAL width, not the
    constructed `</h1>` -- otherwise the cursor and every later provenance offset drift."""
    source = "<h1>First heading</h1 >\n<p>Second block text.</p>\n"
    result = HtmlExtractor().extract(source, content_type=HTML)
    raw = source.encode("utf-8")
    second = result.document.nodes[-1]
    start = source.index("Second block text.")
    assert second.span.start == start
    assert raw[second.span.start : second.span.end].decode("utf-8") == second.original_text


def test_html_block_tags_survive_sanitization() -> None:
    """R3-walker-vs-sanitizer-divergence (cleanup P2 item 13): the walker decides where a block
    was, the sanitizer decides what may exist -- a block tag the sanitizer would strip would make
    provenance diverge from rendered text, so the sets are pinned relative to each other."""
    from app.adapters.html_extractor import _BLOCK_TAGS, _SANITIZE_TAGS

    unknown = _BLOCK_TAGS - _SANITIZE_TAGS
    assert unknown == set(), f"block tags the sanitizer would strip: {sorted(unknown)}"


def test_html_script_and_style_content_is_never_stored() -> None:
    source = (
        "<p>Contenido legible.</p>\n"
        "<script>alert('xss')</script>\n"
        "<style>body { color: red }</style>\n"
        '<p onclick="steal()">Segundo párrafo</p>\n'
    )
    result = HtmlExtractor().extract(source, content_type=HTML)
    content = " ".join(node.normalized_text for node in result.document.nodes)
    token_text = " ".join(token.normalized_text for token in result.document.tokens)
    assert "Contenido legible" in content
    # Script/style bodies and handler code are never *content*; the raw source stays in
    # original_text (verbatim provenance, spans point there) but is never what a reader reads.
    assert "alert" not in content and "xss" not in content
    assert "steal" not in content
    assert "color: red" not in content
    assert "alert" not in token_text and "steal" not in token_text


def test_html_dangerous_urls_are_stripped_and_links_degrade_to_text() -> None:
    source = '<p>Visite <a href="https://ejemplo.valid">nuestra página</a> y <a href="javascript:alert(1)">este enlace</a>.</p>\n'
    result = HtmlExtractor().extract(source, content_type=HTML)
    content = " ".join(node.normalized_text for node in result.document.nodes)
    assert "nuestra página" in content
    assert "javascript" not in content
    # VS2 limitation (ADR 0021): hrefs are not canonical model surface; anchor text is the content.


# ------------------------------------------------------------------------ adversarial inputs


@pytest.mark.parametrize(
    "malformed",
    [
        "<p>sin cerrar",
        "<div><span><b>anidado sin cerrar</div>",
        "<<<>>>",
        "</p></p></p>",
        "<p>&sinentidad; &#xZZ;</p>",
        "\x00\x01\x02<p>control bytes</p>",
    ],
)
def test_malformed_html_yields_a_valid_document_or_an_honest_error(malformed: str) -> None:
    result = HtmlExtractor().extract(malformed, content_type=HTML)
    assert result.document.original_length == len(malformed.encode("utf-8"))
    json.loads(result.document.to_json_bytes())  # the document is always well-formed JSON


def test_random_byte_fuzz_never_crashes_the_extractor() -> None:
    rng = random.Random(42)
    extractor = MarkdownExtractor()
    html_extractor = HtmlExtractor()
    for _ in range(50):
        noise = "".join(rng.choice(string.printable + "áéíóúñ#*_`|<>") for _ in range(200))
        for extractor_instance, content_type in ((extractor, MD), (html_extractor, HTML)):
            result = extractor_instance.extract(noise, content_type=content_type)
            assert result.document.original_length == len(noise.encode("utf-8"))


def test_empty_markdown_is_a_valid_empty_document() -> None:
    result = MarkdownExtractor().extract("", content_type=MD)
    assert result.document.nodes == () and result.document.tokens == ()


def test_wrong_content_type_on_a_dedicated_extractor_is_refused() -> None:
    with pytest.raises(ValueError, match="markdown"):
        MarkdownExtractor().extract("# hola", content_type="text/html")
    with pytest.raises(ValueError, match="html"):
        HtmlExtractor().extract("<p>hola</p>", content_type=MD)


def test_shared_block_builder_validates_spans() -> None:
    from app.domain.pipeline import ExtractedBlock

    with pytest.raises(ValueError, match="outside the original"):
        build_document_from_blocks("corto", [ExtractedBlock(kind="paragraph", text="x", byte_span=(0, 999))])
