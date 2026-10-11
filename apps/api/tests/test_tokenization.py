"""Language detection, sentence segmentation, and the word-equivalent tokenizer (package F2-02).

Hermetic unit tests with fixed literals only. The tests pin:

- the language matrix, including every honest failure path (mixed scripts, unknown scripts,
  stopword-profile ties, letterless text) — detection must be weak exactly where it is weak,
- sentence segmentation's conservative rules (digits after a dot never split; stacked terminators
  and closers attach to the sentence they end),
- the word-equivalent policy: URLs/emails/grouped numbers/hyphenated compounds stay single tokens,
  edge punctuation is stripped from display text but provenance stays in original byte space,
- long-token hard splits, chunking with sentence-boundary preference, config pinning, determinism.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_tokenization.py -q`
"""

from __future__ import annotations

import pytest
from app.domain.normalization import normalize
from app.domain.tokenization import (
    TOKENIZER_POLICY_VERSION,
    DetectedLanguage,
    TokenizerConfig,
    assign_chunks,
    detect_language,
    split_sentences,
    tokenize,
)

# One fixed prose sample per stopword profile, chosen so the profile's function words dominate.
_PROFILE_SAMPLES: tuple[tuple[str, str], ...] = (
    ("en", "The cat is on the table and it is not in the house for the dog."),
    ("es", "El gato está en la casa y el perro está en el jardín de la casa."),
    ("fr", "Le chat est dans la maison et le chien est dans le jardin de la ville."),
    ("de", "Der Hund ist in dem Haus und die Katze ist auf dem Tisch in der Küche."),
    ("pt", "O menino e a menina estão no jardim do meu vizinho com os seus amigos."),
    ("it", "Il gatto è nel giardino e il cane è nella stanza con il bambino."),
)


@pytest.mark.parametrize(("expected_tag", "sample"), _PROFILE_SAMPLES)
def test_stopword_profiles_detect_their_language_with_high_confidence(expected_tag: str, sample: str) -> None:
    assert detect_language(sample) == DetectedLanguage(tag=expected_tag, confidence="high")


def test_mixed_language_tie_is_und_low_not_a_coin_flip() -> None:
    # Equal stopword hits for two profiles: no honest winner, so no tag.
    assert detect_language("the el the el the el") == DetectedLanguage(tag="und", confidence="low")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Привет мир, как дела сегодня", DetectedLanguage(tag="und", confidence="medium")),
        ("Καλημέρα κόσμε", DetectedLanguage(tag="und", confidence="medium")),
        ("مرحبا بالعالم", DetectedLanguage(tag="und", confidence="medium")),
        ("שלום עולם", DetectedLanguage(tag="und", confidence="medium")),
        ("これは日本語のテキストです。", DetectedLanguage(tag="ja", confidence="high")),
        ("这是中文文本，没有假名。", DetectedLanguage(tag="zh", confidence="high")),  # noqa: RUF001 - Chinese prose
        ("이것은한국어텍스트입니다", DetectedLanguage(tag="ko", confidence="high")),
        ("12345 67890 ... ---", DetectedLanguage(tag="und", confidence="low")),
        ("", DetectedLanguage(tag="und", confidence="low")),
        ("   ", DetectedLanguage(tag="und", confidence="low")),
    ],
)
def test_language_matrix(text: str, expected: DetectedLanguage) -> None:
    assert detect_language(text) == expected


def test_mixed_scripts_under_threshold_are_und_low() -> None:
    assert detect_language("hello мир hello мир hello мир") == DetectedLanguage(tag="und", confidence="low")


def test_dominant_script_with_minor_leakage_still_detects() -> None:
    # One foreign word inside English prose: the dominant script stays above the threshold.
    assert detect_language("The cat is on the table and it is not in the house for the dogディスク.") == (
        DetectedLanguage(tag="en", confidence="high")
    )


@pytest.mark.parametrize(
    ("text", "expected_bounds"),
    [
        ("One. Two! Three?", (4, 9, 16)),
        ("A. b", (2, 4)),
        ("The value 3.5 stays one sentence.", (33,)),
        ("Wow!! Really?", (5, 13)),
        ("He said «Stop.» Then left.", (15, 26)),
        ("no terminal punctuation here", (28,)),
        ("", ()),
    ],
)
def test_sentence_segmentation_bounds(text: str, expected_bounds: tuple[int, ...]) -> None:
    sentences = split_sentences(text)
    assert tuple(sentence.char_end for sentence in sentences) == expected_bounds
    # Bounds tile the text without overlap.
    previous_end = 0
    for sentence in sentences:
        assert sentence.char_start >= previous_end
        previous_end = sentence.char_end
    if sentences:
        assert sentences[0].char_start == 0
        assert sentences[-1].char_end == len(text)


def test_word_equivalent_policy_keeps_compound_inputs_whole() -> None:
    normalized, _ = normalize(
        "Visit https://rsvp.dev/x or mail user@example.org for 1.000,50 EUR by 17:30, 3.5M total."
    )
    tokens, report = tokenize(normalized)
    texts = [token.text for token in tokens]
    assert "https://rsvp.dev/x" in texts
    assert "user@example.org" in texts
    assert "1.000,50" in texts
    assert "17:30" in texts
    assert "3.5M" in texts
    assert report.long_token_splits == 0


def test_edge_punctuation_is_stripped_from_text_but_provenance_stays_exact() -> None:
    normalized, _ = normalize('He said "well-known words." Then left.')
    tokens, _ = tokenize(normalized)
    by_text = {token.text: token for token in tokens}
    assert "well-known" in by_text  # the interior hyphen survives; the trailing period does not
    token = by_text["well-known"]
    original = b'He said "well-known words." Then left.'
    # The span covers exactly the source characters of the display text.
    assert original[token.byte_span[0] : token.byte_span[1]].decode("utf-8") == "well-known"
    assert "said" in by_text
    assert "words" in by_text  # sentence-final period stripped, quotes were separate words


def test_tokens_tile_sentences_and_carry_sentence_indexes() -> None:
    normalized, _ = normalize("First sentence here. Second one!")
    tokens, report = tokenize(normalized)
    assert report.sentence_count == 2
    first = [token for token in tokens if token.sentence_index == 0]
    second = [token for token in tokens if token.sentence_index == 1]
    assert [token.text for token in first] == ["First", "sentence", "here"]
    assert [token.text for token in second] == ["Second", "one"]


def test_long_tokens_are_hard_split_at_the_display_bound() -> None:
    long_url = "https://example.com/" + "a" * 60
    text = f"see {long_url} now"
    normalized, _ = normalize(text)
    tokens, report = tokenize(normalized)
    pieces = [token for token in tokens if token.text.startswith("https") or set(token.text) == {"a"}]
    assert [len(piece.text) for piece in pieces] == [24, 24, 24, 8]
    assert report.long_token_splits == 1
    # Each piece maps to its exact source bytes.
    original = text.encode("utf-8")
    for token in tokens:
        assert original[token.byte_span[0] : token.byte_span[1]].decode("utf-8") == token.text


def test_chunks_are_fixed_size_within_a_sentence() -> None:
    keys = (0, 0, 0, 0, 0, 0, 0)
    assert assign_chunks(keys, TokenizerConfig(chunk_size=3)) == (0, 0, 0, 1, 1, 1, 2)


def test_chunks_prefer_sentence_boundaries() -> None:
    # 2 tokens in sentence 0, then a new sentence: the boundary opens a fresh chunk.
    keys = (0, 0, 1, 1, 1, 1)
    assert assign_chunks(keys, TokenizerConfig(chunk_size=3)) == (0, 0, 1, 1, 1, 2)


def test_chunks_never_bridge_a_node_boundary() -> None:
    # Sentence keys jump at node boundaries (the pipeline offsets per node), forcing a new chunk
    # even when the previous chunk is not full.
    keys = (0, 0, 0, 1_000_000, 1_000_000)
    assert assign_chunks(keys, TokenizerConfig(chunk_size=3)) == (0, 0, 0, 1, 1)


def test_empty_text_tokenizes_to_nothing() -> None:
    normalized, _ = normalize("")
    tokens, report = tokenize(normalized)
    assert tokens == ()
    assert report.token_count == 0
    assert report.sentence_count == 0


def test_tokenizer_config_pin_and_bounds() -> None:
    with pytest.raises(ValueError, match="policy version"):
        TokenizerConfig(policy_version=TOKENIZER_POLICY_VERSION + 1)
    with pytest.raises(ValueError, match="chunk_size"):
        TokenizerConfig(chunk_size=0)
    with pytest.raises(ValueError, match="max_token_length"):
        TokenizerConfig(max_token_length=0)


def test_tokenization_is_deterministic() -> None:
    normalized, _ = normalize("Determinism matters. The same text, twice — identical tokens, always.")
    first, first_report = tokenize(normalized)
    second, second_report = tokenize(normalized)
    assert first == second
    assert first_report == second_report
