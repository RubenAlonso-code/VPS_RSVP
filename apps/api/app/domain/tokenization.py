"""Deterministic language detection, sentence segmentation, and word-equivalent tokenization (F2-02).

Pure domain: stdlib only, no I/O, no randomness. The exact same input always yields the exact same
tokens — pinned by tests.

The policy is **word-equivalent** (``TOKENIZER_POLICY_VERSION = 1``): one token is one
whitespace-delimited word of the normalized text. That single rule buys everything the plan asks
for without special cases:

- URLs, emails, and grouped numbers (``1.000,50``, ``3.5M``, ``17:30``) stay single tokens because
  they contain no whitespace; interior punctuation is never a split point.
- Hyphenated compounds (``well-known``) keep the hyphen inside one token, because only *edge*
  punctuation is stripped.
- Edge punctuation (a sentence-final period, an opening quote) is stripped from the token text;
  the stripped characters belong to no token, but their bytes stay covered by the node's span,
  so provenance stays exact.
- A token longer than the RSVP display bound is hard-split at the bound and the split is counted in
  the report — the *client* decides how to present fragments; the pipeline never invents
  hyphenation or ellipses.

Language detection is deliberately weak: script coverage plus small stopword profiles for
{en, es, fr, de, pt, it}. Anything it cannot support honestly — unknown scripts, mixed scripts, a
Latin language outside the profiles — comes back ``und`` with ``low`` (or ``medium`` when at least
the script was identified). Detection only fills a default; F2-03 exposes the user-correction path,
and a caller-supplied override always wins. Kana and CJK ideographs count as one script *family*
for dominance, so naturally mixed Japanese text is not mistaken for "mixed scripts".

Chunking (the RSVP pacing unit) is a pure function over the ordered token list: fixed-size groups
(default 3) that prefer to start a fresh chunk at a sentence boundary. Chunks are derived, not
stored — the canonical model keeps tokens only, so the grouping can evolve without a schema change.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from typing import Literal

from app.domain.normalization import NormalizedText

# The tokenizer contract version. A pipeline result records which policy produced its tokens;
# re-tokenizing with a different policy version is a deliberate decision, never an accident.
TOKENIZER_POLICY_VERSION = 1

# RSVP display bound: a token longer than this is hard-split. Bounded well below the canonical
# model's MAX_TOKEN_TEXT_LENGTH (128) so even a single piece always fits the model.
DEFAULT_MAX_TOKEN_LENGTH = 24

DEFAULT_CHUNK_SIZE = 3

Confidence = Literal["high", "medium", "low"]

_TERMINAL_PUNCTUATION = ".!?\u2026\u3002\uff01\uff1f"
_CLOSERS = "\"'\u00bb\u00ab\u201d\u2019)]}"
# Edge punctuation stripped from token text. Interior punctuation is never touched, so grouped
# numbers, URLs, emails, and hyphenated compounds survive intact.
_EDGE_PUNCTUATION = frozenset(string.punctuation + "\u00a1\u00bf\u00ab\u00bb\u201c\u201d\u2018\u2019\u2013\u2014\u2026")

# Stopword profiles: small, hand-picked, deterministic. Coverage — not exhaustiveness — is the
# point: enough function words that real prose in the language hits the confidence thresholds.
_STOPWORD_PROFILES: dict[str, frozenset[str]] = {
    "en": frozenset(
        [
            "the",
            "and",
            "of",
            "to",
            "in",
            "is",
            "that",
            "it",
            "for",
            "with",
            "was",
            "are",
            "this",
            "be",
            "on",
            "not",
            "have",
            "has",
            "they",
            "you",
            "from",
            "as",
            "at",
            "but",
            "his",
            "her",
            "its",
        ]
    ),
    "es": frozenset(
        [
            "el",
            "la",
            "los",
            "las",
            "de",
            "que",
            "y",
            "en",
            "un",
            "una",
            "es",
            "por",
            "con",
            "para",
            "del",
            "se",
            "no",
            "su",
            "al",
            "está",
            "son",
            "como",
            "más",
            "pero",
            "sus",
            "ya",
            "o",
            "u",
        ]
    ),
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "de",
            "des",
            "du",
            "et",
            "est",
            "en",
            "que",
            "qui",
            "dans",
            "pour",
            "pas",
            "une",
            "un",
            "sur",
            "avec",
            "il",
            "ce",
            "ne",
            "au",
            "se",
            "son",
            "mais",
            "tout",
            "plus",
        ]
    ),
    "de": frozenset(
        [
            "der",
            "die",
            "das",
            "und",
            "ist",
            "von",
            "zu",
            "den",
            "mit",
            "sich",
            "auf",
            "für",
            "nicht",
            "ein",
            "eine",
            "dem",
            "auch",
            "als",
            "wie",
            "aus",
            "bei",
            "wird",
            "werden",
            "war",
        ]
    ),
    "pt": frozenset(
        [
            "o",
            "a",
            "os",
            "as",
            "de",
            "que",
            "e",
            "do",
            "da",
            "em",
            "um",
            "uma",
            "com",
            "para",
            "por",
            "não",
            "se",
            "no",
            "na",
            "dos",
            "das",
            "ao",
            "pelo",
            "pela",
            "mais",
            "como",
            "mas",
            "seu",
        ]
    ),
    "it": frozenset(
        [
            "il",
            "la",
            "i",
            "le",
            "di",
            "che",
            "e",
            "un",
            "una",
            "in",
            "sono",
            "non",
            "per",
            "con",
            "del",
            "della",
            "si",
            "è",
            "gli",
            "nel",
            "alla",
            "dello",
            "anche",
            "più",
            "ma",
            "come",
            "suo",
        ]
    ),
}

# Letter ranges per script. Range membership keeps detection allocation-light and deterministic.
_SCRIPT_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "latin": (
        (0x41, 0x5A),
        (0x61, 0x7A),
        (0xAA, 0xAA),
        (0xBA, 0xBA),
        (0xC0, 0xD6),
        (0xD8, 0xF6),
        (0xF8, 0x2AF),
        (0x1E00, 0x1EFF),
    ),
    "greek": ((0x370, 0x3FF), (0x1F00, 0x1FFF)),
    "cyrillic": ((0x400, 0x52F),),
    "hebrew": ((0x590, 0x5FF),),
    "arabic": ((0x600, 0x6FF), (0x750, 0x77F)),
    "devanagari": ((0x900, 0x97F),),
    "kana": ((0x3040, 0x30FF),),
    "cjk_ideograph": ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF)),
    "hangul": ((0x1100, 0x11FF), (0x3130, 0x318F), (0xAC00, 0xD7AF)),
}

# Kana and CJK ideographs form one script family for dominance: Japanese prose mixes both by design.
_SCRIPT_FAMILIES: dict[str, str] = {
    "latin": "latin",
    "greek": "greek",
    "cyrillic": "cyrillic",
    "hebrew": "hebrew",
    "arabic": "arabic",
    "devanagari": "devanagari",
    "kana": "cjk",
    "cjk_ideograph": "cjk",
    "hangul": "hangul",
}

# A single dominant script family must cover at least this share of the letters, or the text is
# treated as mixed. (80%: real prose in one script dominates; anything near a 50/50 split is mixed.)
_SINGLE_SCRIPT_THRESHOLD = 0.8
# Stopword share (stopword hits / words) for the confidence tiers on Latin text.
_HIGH_CONFIDENCE_SHARE = 0.20
_MEDIUM_CONFIDENCE_SHARE = 0.10

# Words for the Latin stopword profiles: letter runs, allowing an interior apostrophe (English "don't").
_WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TokenizerConfig:
    """The versioned tokenization contract.

    ``policy_version`` must equal :data:`TOKENIZER_POLICY_VERSION`; the constructor rejects anything
    else. A document built by policy version N is only ever rebuilt by the same version (the F2-03
    retry path checks the versions recorded in the pipeline report).
    """

    policy_version: int = TOKENIZER_POLICY_VERSION
    chunk_size: int = DEFAULT_CHUNK_SIZE
    max_token_length: int = DEFAULT_MAX_TOKEN_LENGTH

    def __post_init__(self) -> None:
        if self.policy_version != TOKENIZER_POLICY_VERSION:
            raise ValueError(
                f"tokenizer config declares policy version {self.policy_version}; "
                f"this module implements version {TOKENIZER_POLICY_VERSION} only"
            )
        if self.chunk_size < 1:
            raise ValueError("chunk_size must be at least 1")
        if self.max_token_length < 1:
            raise ValueError("max_token_length must be at least 1")


@dataclass(frozen=True, slots=True)
class DetectedLanguage:
    """A BCP-47 tag plus how much the detector is willing to claim for it."""

    tag: str
    confidence: Confidence


@dataclass(frozen=True, slots=True)
class TokenizationReport:
    """What the tokenizer did, counted for the pipeline report.

    ``chunk_count`` is filled by the pipeline after :func:`assign_chunks` runs; ``tokenize`` reports
    it as 0 because chunking is a separate, optional step over the token list.
    """

    policy_version: int
    token_count: int
    sentence_count: int
    long_token_splits: int
    chunk_count: int = 0


@dataclass(frozen=True, slots=True)
class TokenizedToken:
    """One word-equivalent token, in normalized character space and original byte space.

    ``text`` is the display text (edge punctuation stripped, so it can differ from the source bytes
    the span covers); ``char_start``/``char_end`` are the half-open bounds in the normalized text
    the token was cut from; ``byte_span`` is the original byte range the token stands for.
    ``sentence_index`` positions the token inside its text's sentence sequence. Chunking is
    deliberately not a token field: the canonical model stores tokens only, and
    :func:`assign_chunks` derives chunk indexes over any ordered token sequence, so the pacing
    policy can evolve without a schema change.
    """

    text: str
    char_start: int
    char_end: int
    byte_span: tuple[int, int]
    sentence_index: int


@dataclass(frozen=True, slots=True)
class SentenceRange:
    """One sentence of the normalized text, in normalized character space."""

    char_start: int
    char_end: int


def _script_of(char: str) -> str | None:
    code = ord(char)
    for script, ranges in _SCRIPT_RANGES.items():
        for start, end in ranges:
            if start <= code <= end:
                return script
    return None


def detect_language(text: str) -> DetectedLanguage:
    """Return the language tag and confidence for ``text`` — honestly weak by design.

    Latin text is matched against the stopword profiles (high at a 0.20 stopword share, medium at
    0.10, ``und``/``low`` below); the CJK family disambiguates (kana present → ``ja``, hangul →
    ``ko``, ideographs alone → ``zh``); other single scripts come back ``und``/``medium`` (script
    identified, language not guessed); mixed scripts and letterless text come back ``und``/``low``.
    """
    script_counts: dict[str, int] = {}
    letters = 0
    for char in text:
        if not char.isalpha():
            continue
        letters += 1
        script = _script_of(char)
        if script is not None:
            script_counts[script] = script_counts.get(script, 0) + 1
    if letters == 0 or not script_counts:
        return DetectedLanguage(tag="und", confidence="low")

    family_counts: dict[str, int] = {}
    for script, count in script_counts.items():
        family = _SCRIPT_FAMILIES[script]
        family_counts[family] = family_counts.get(family, 0) + count
    ranked = sorted(family_counts.items(), key=lambda item: (-item[1], item[0]))
    dominant, dominant_count = ranked[0]
    if len(ranked) > 1 and dominant_count / letters < _SINGLE_SCRIPT_THRESHOLD:
        return DetectedLanguage(tag="und", confidence="low")

    if dominant == "cjk":
        if script_counts.get("kana", 0) > 0:
            return DetectedLanguage(tag="ja", confidence="high")
        return DetectedLanguage(tag="zh", confidence="high")
    if dominant == "hangul":
        return DetectedLanguage(tag="ko", confidence="high")
    if dominant == "latin":
        return _detect_latin(text)
    # A single non-Latin script without a profile: the script is identified, the language is not.
    return DetectedLanguage(tag="und", confidence="medium")


def _detect_latin(text: str) -> DetectedLanguage:
    words = [match.group(0).lower() for match in _WORD_RE.finditer(text)]
    if not words:
        return DetectedLanguage(tag="und", confidence="low")
    tags = sorted(_STOPWORD_PROFILES)
    hit_counts = [sum(1 for word in words if word in _STOPWORD_PROFILES[tag]) for tag in tags]
    best_hits = max(hit_counts, default=0)
    if best_hits == 0:
        return DetectedLanguage(tag="und", confidence="low")
    if hit_counts.count(best_hits) > 1:
        # Several profiles tie: picking one alphabetically would be a coin flip. Honest answer: no.
        return DetectedLanguage(tag="und", confidence="low")
    best_tag = tags[hit_counts.index(best_hits)]
    share = best_hits / len(words)
    if share >= _HIGH_CONFIDENCE_SHARE:
        return DetectedLanguage(tag=best_tag, confidence="high")
    if share >= _MEDIUM_CONFIDENCE_SHARE:
        return DetectedLanguage(tag=best_tag, confidence="medium")
    return DetectedLanguage(tag="und", confidence="low")


def split_sentences(text: str) -> tuple[SentenceRange, ...]:
    """Return sentence bounds over ``text`` in normalized character space.

    Conservative: a terminal punctuation mark ends a sentence only when followed by whitespace or
    end of text (optionally through closing quotes/brackets or stacked terminators). A period
    followed by a digit never ends a sentence, so ``3.5`` and ``1.000,50`` stay whole. Text without
    sentence-ending punctuation is one sentence.
    """
    ranges: list[SentenceRange] = []
    length = len(text)
    start = 0
    index = 0
    while index < length:
        if text[index] not in _TERMINAL_PUNCTUATION:
            index += 1
            continue
        end = index + 1
        while end < length and text[end] in _TERMINAL_PUNCTUATION:
            end += 1
        while end < length and text[end] in _CLOSERS:
            end += 1
        if end >= length or text[end].isspace():
            if end > start:
                ranges.append(SentenceRange(char_start=start, char_end=end))
            start = end
            index = end
            continue
        # Not followed by whitespace (e.g. the dot in "3.5"): not a sentence end; keep scanning.
        index = end
    if length > start:
        ranges.append(SentenceRange(char_start=start, char_end=length))
    return tuple(ranges)


def _display_form(word: str) -> tuple[str, int, int]:
    """Return the display text of a word and its leading/trailing punctuation widths.

    URLs and emails (containing ``@`` or ``://``) keep every character. Otherwise edge punctuation
    is stripped, and a word that is *all* punctuation keeps its original form — an empty token
    helps nobody, and the original span stays honest.
    """
    if "@" in word or "://" in word:
        return word, 0, 0
    edges = "".join(_EDGE_PUNCTUATION)
    lead = len(word) - len(word.lstrip(edges))
    trail = len(word) - len(word.rstrip(edges))
    display = word[lead : len(word) - trail] if trail else word[lead:]
    if not display:
        return word, 0, 0
    return display, lead, trail


def tokenize(
    normalized: NormalizedText, config: TokenizerConfig | None = None
) -> tuple[tuple[TokenizedToken, ...], TokenizationReport]:
    """Cut the normalized text into word-equivalent tokens with original byte spans.

    Long tokens (over ``max_token_length`` after edge stripping) are hard-split at the bound and
    the split is counted; each piece carries its own byte span. Deterministic: the same buffer and
    config always produce the same tokens.
    """
    cfg = config if config is not None else TokenizerConfig()
    sentences = split_sentences(normalized.text)
    sentence_starts = [sentence.char_start for sentence in sentences]

    tokens: list[TokenizedToken] = []
    long_token_splits = 0
    length = len(normalized.text)
    index = 0
    while index < length:
        if normalized.text[index].isspace():
            index += 1
            continue
        word_start = index
        while index < length and not normalized.text[index].isspace():
            index += 1
        word = normalized.text[word_start:index]
        display, lead, _trail = _display_form(word)
        display_start = word_start + lead
        display_end = display_start + len(display)

        sentence_index = 0
        for position, boundary in enumerate(sentence_starts):
            if boundary <= word_start:
                sentence_index = position
            else:
                break

        pieces: list[tuple[int, int]] = []
        if len(display) > cfg.max_token_length:
            for piece_start in range(display_start, display_end, cfg.max_token_length):
                pieces.append((piece_start, min(piece_start + cfg.max_token_length, display_end)))
            long_token_splits += 1
        else:
            pieces.append((display_start, display_end))

        for piece_start, piece_end in pieces:
            byte_start, byte_end = normalized.slice_byte_span(piece_start, piece_end)
            tokens.append(
                TokenizedToken(
                    text=normalized.text[piece_start:piece_end],
                    char_start=piece_start,
                    char_end=piece_end,
                    byte_span=(byte_start, byte_end),
                    sentence_index=sentence_index,
                )
            )

    report = TokenizationReport(
        policy_version=cfg.policy_version,
        token_count=len(tokens),
        sentence_count=len(sentences),
        long_token_splits=long_token_splits,
    )
    return tuple(tokens), report


def assign_chunks(sentence_keys: tuple[int, ...], config: TokenizerConfig | None = None) -> tuple[int, ...]:
    """Return one chunk index per sentence key: fixed-size groups with sentence-boundary preference.

    ``sentence_keys`` are the sentence positions of an ordered token sequence, with any monotone
    scheme the caller likes (a pipeline offsets per node so a node boundary always forces a fresh
    sentence). A new chunk starts when the current one is full, or when the sentence changes while
    the current chunk is non-empty — so a short final sentence yields a short chunk instead of
    dragging the next sentence's opening words into it. Pure and deterministic.
    """
    cfg = config if config is not None else TokenizerConfig()
    chunk_indexes: list[int] = []
    current_chunk = -1
    current_size = 0
    previous_sentence = -1
    for sentence in sentence_keys:
        sentence_changed = sentence != previous_sentence
        if current_size == 0 or current_size >= cfg.chunk_size or (sentence_changed and current_size > 0):
            current_chunk += 1
            current_size = 0
        current_size += 1
        previous_sentence = sentence
        chunk_indexes.append(current_chunk)
    return tuple(chunk_indexes)
