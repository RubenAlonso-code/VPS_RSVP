"""The deterministic NLP feature pipeline's registry and language routing (F7-02, ADR 0039).

The pipeline is the model, pinned by version (D2): `NLP_MODEL_VERSION` names the exact extractor
behavior, the registry resolves known versions and refuses unknown ones — reproducibility comes
from pinning our own version, not a third-party model. Language routing (D3) selects a feature
profile by primary subtag; unsupported or absent languages degrade safely to the minimal profile
and never raise.
"""

from __future__ import annotations

from collections.abc import Callable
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


def _extract_nlp_1_0_0(text: str) -> dict[str, object]:
    """Placeholder extractor for the pinned version; the real one lands with the feature work."""
    return {"text_length": len(text)}


_MODEL_REGISTRY: dict[str, Callable[[str], dict[str, object]]] = {
    NLP_MODEL_VERSION: _extract_nlp_1_0_0,
}


def model_for_version(version: str) -> Callable[[str], dict[str, object]] | None:
    """Resolve a pinned model version to its extractor, or None for unknown versions (D2)."""
    return _MODEL_REGISTRY.get(version)
