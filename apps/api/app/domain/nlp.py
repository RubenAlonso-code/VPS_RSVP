"""The deterministic NLP feature pipeline's registry and language routing (F7-02, ADR 0039).

The pipeline is the model, pinned by version (D2): `NLP_MODEL_VERSION` names the exact extractor
behavior, the registry resolves known versions and refuses unknown ones — reproducibility comes
from pinning our own version, not a third-party model. Language routing (D3) selects a feature
profile by primary subtag; unsupported or absent languages degrade safely to the minimal profile
and never raise.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

NLP_MODEL_VERSION = "nlp-1.0.0"

FULL_PROFILE_LANGUAGES = frozenset({"es", "en"})


class LanguageProfile(StrEnum):
    """How much of the feature set a language's routing allows (ADR 0039 D3)."""

    FULL = "full"
    MINIMAL = "minimal"


def _primary_subtag(language: str | None) -> str | None:
    if not isinstance(language, str) or language == "":
        return None
    return language.split("-")[0].lower()


def profile_for_language(language: str | None) -> LanguageProfile:
    """Select the feature profile for a language; anything unsupported degrades safely (D3)."""
    primary = _primary_subtag(language)
    if primary is not None and primary in FULL_PROFILE_LANGUAGES:
        return LanguageProfile.FULL
    return LanguageProfile.MINIMAL


@dataclass(frozen=True)
class ChunkFeatures:
    """Per-chunk (blank-line paragraph) counts (ADR 0039 D1)."""

    sentence_count: int
    word_count: int


@dataclass(frozen=True)
class DifficultyEstimate:
    """A lexical difficulty ESTIMATE — never a property of the reader (ADR 0039 D6)."""

    score: float
    label: str
    confidence: float


@dataclass(frozen=True)
class NlpFeatures:
    """One document's deterministic feature artifact (ADR 0039 D1/D3/D4)."""

    model_version: str
    language: str | None
    profile: LanguageProfile
    degraded: bool
    confidence: float
    sentences: tuple[str, ...]
    word_count: int
    unique_word_ratio: float
    avg_word_length: float
    avg_sentence_length: float
    chunks: tuple[ChunkFeatures, ...]
    difficulty: DifficultyEstimate
    entities: tuple[str, ...]


def _tokens(sentence: str) -> list[str]:
    return _WORD_PATTERN.findall(sentence)


def _split_sentences(text: str) -> tuple[str, ...]:
    return tuple(match.strip() for match in _SENTENCE_PATTERN.findall(text) if match.strip())


def _difficulty(words: list[str], sentence_count: int) -> DifficultyEstimate:
    if not words or sentence_count == 0:
        return DifficultyEstimate(score=0.0, label="unavailable", confidence=0.0)
    avg_sentence_length = len(words) / sentence_count
    avg_word_length = sum(len(word) for word in words) / len(words)
    rare_ratio = sum(1 for word in words if len(word) >= 9) / len(words)
    score = min(
        0.5 * min(avg_sentence_length / 25, 1.0)
        + 0.3 * min(avg_word_length / 10, 1.0)
        + 0.2 * rare_ratio,
        1.0,
    )
    score = round(score, 4)
    label = "easy" if score < 0.34 else ("medium" if score < 0.67 else "hard")
    return DifficultyEstimate(score=score, label=label, confidence=0.5)


def _clean(token: str) -> str:
    return token.strip(_TOKEN_TRIM)


def _entities(sentences: tuple[str, ...]) -> tuple[str, ...]:
    """Rule-based mentions: capitalized runs strictly after a sentence's first token.

    Sentence-initial capitals are grammatically ambiguous (Spanish capitalizes nothing but
    names, yet every sentence starts capitalized) — they are never entity evidence. Mentions
    are ordered longest first (most specific), ties by first appearance.
    """
    mentions: list[str] = []
    positions: dict[str, int] = {}
    offset = 0

    def flush(run: list[str], index: int) -> None:
        if not run:
            return
        mention = " ".join(_clean(part) for part in run)
        if mention not in positions:
            positions[mention] = offset + index
            mentions.append(mention)

    for sentence in sentences:
        tokens = sentence.split()
        run: list[str] = []
        for index, token in enumerate(tokens):
            if index == 0:
                flush(run, index)
                run = []
                continue
            clean = _clean(token)
            if clean and clean[0].isupper():
                run.append(token)
                continue
            flush(run, index)
            run = []
        flush(run, len(tokens))
        offset += len(tokens)
    ordered = sorted(mentions, key=lambda mention: (-len(mention), positions[mention]))
    return tuple(ordered)


def extract_features(text: str, language: str | None) -> NlpFeatures:
    """Compute the deterministic feature artifact for one document text (ADR 0039 D1/D3)."""
    profile = profile_for_language(language)
    sentences = _split_sentences(text)
    words: list[str] = []
    for sentence in sentences:
        words.extend(_tokens(sentence))
    word_count = len(words)
    unique_word_ratio = (len({word.lower() for word in words}) / word_count) if word_count else 0.0
    avg_word_length = (sum(len(word) for word in words) / word_count) if word_count else 0.0
    avg_sentence_length = (word_count / len(sentences)) if sentences else 0.0

    chunks: list[ChunkFeatures] = []
    stripped = text.strip()
    if stripped:
        for chunk_text in _CHUNK_SPLIT.split(stripped):
            chunk_sentences = _split_sentences(chunk_text)
            chunk_words = [word for sentence in chunk_sentences for word in _tokens(sentence)]
            if chunk_words:
                chunks.append(
                    ChunkFeatures(sentence_count=len(chunk_sentences), word_count=len(chunk_words))
                )

    full = profile is LanguageProfile.FULL
    if full:
        difficulty = _difficulty(words, len(sentences))
        entities = _entities(sentences)
        confidence = 1.0
    else:
        difficulty = DifficultyEstimate(score=0.0, label="unavailable", confidence=0.0)
        entities = ()
        confidence = 0.3

    return NlpFeatures(
        model_version=NLP_MODEL_VERSION,
        language=language,
        profile=profile,
        degraded=not full,
        confidence=confidence,
        sentences=sentences,
        word_count=word_count,
        unique_word_ratio=unique_word_ratio,
        avg_word_length=avg_word_length,
        avg_sentence_length=avg_sentence_length,
        chunks=tuple(chunks),
        difficulty=difficulty,
        entities=entities,
    )


def features_to_json(features: NlpFeatures) -> dict[str, object]:
    """The artifact's JSON shape — the schema the repository persists (ADR 0039 D4)."""
    return {
        "model_version": features.model_version,
        "language": features.language,
        "profile": features.profile.value,
        "degraded": features.degraded,
        "confidence": features.confidence,
        "sentences": list(features.sentences),
        "word_count": features.word_count,
        "unique_word_ratio": round(features.unique_word_ratio, 4),
        "avg_word_length": round(features.avg_word_length, 4),
        "avg_sentence_length": round(features.avg_sentence_length, 4),
        "chunks": [
            {"sentence_count": chunk.sentence_count, "word_count": chunk.word_count}
            for chunk in features.chunks
        ],
        "difficulty": {
            "score": features.difficulty.score,
            "label": features.difficulty.label,
            "confidence": features.difficulty.confidence,
        },
        "entities": list(features.entities),
    }


_SENTENCE_PATTERN = re.compile(r"[^.!?…]+[.!?…]+")
_WORD_PATTERN = re.compile(r"\w+")
_CHUNK_SPLIT = re.compile(r"\n\s*\n")
_TOKEN_TRIM = "¿¡.,;:!?…\"'()«»"

_MODEL_REGISTRY: dict[str, Callable[[str, str | None], NlpFeatures]] = {
    NLP_MODEL_VERSION: extract_features,
}


def model_for_version(version: str) -> Callable[[str, str | None], NlpFeatures] | None:
    """Resolve a pinned model version to its extractor, or None for unknown versions (D2)."""
    return _MODEL_REGISTRY.get(version)
