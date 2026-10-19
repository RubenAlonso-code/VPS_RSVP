"""Model-registry and language-routing decision tests (F7-02, ADR 0039 D2/D3, S1/S2).

The pipeline is the model, pinned by version: the registry refuses unknown versions. Language
routing selects a feature profile; unsupported or absent languages degrade safely — a minimal
profile with low confidence and an explicit flag — and never raise.
"""

from __future__ import annotations

from app.domain.nlp import (
    NLP_MODEL_VERSION,
    LanguageProfile,
    model_for_version,
    profile_for_language,
)


def test_the_current_model_version_is_pinned_and_the_registry_resolves_it() -> None:
    assert isinstance(NLP_MODEL_VERSION, str) and NLP_MODEL_VERSION
    assert model_for_version(NLP_MODEL_VERSION) is not None


def test_the_registry_refuses_unknown_versions_instead_of_guessing() -> None:
    assert model_for_version("nlp-0.0.0-nonexistent") is None


def test_profiled_languages_get_the_full_profile() -> None:
    for language in ("es", "es-419", "en", "en-GB"):
        profile = profile_for_language(language)
        assert profile is LanguageProfile.FULL


def test_unsupported_and_absent_languages_degrade_to_the_minimal_profile() -> None:
    for language in ("de", "ar", "zh-CN", "not a language", "", None):
        profile = profile_for_language(language)
        assert profile is LanguageProfile.MINIMAL


def test_routing_is_case_insensitive_on_the_primary_subtag() -> None:
    assert profile_for_language("ES") is LanguageProfile.FULL
    assert profile_for_language("EN-gb") is LanguageProfile.FULL
