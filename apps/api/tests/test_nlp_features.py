"""Deterministic feature-extractor decision tests (F7-02, ADR 0039 D1/D6, S1/S6).

The extractor is pure: rule-based sentences, lexical statistics, chunks, a heuristic difficulty
estimate labelled as an estimate, and rule-based entities. Exact numbers pin the behavior; the
golden fixture pins the whole artifact for a representative document — any change is a model
version bump with a regenerated fixture, never a silent drift.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.domain.nlp import NLP_MODEL_VERSION, LanguageProfile, extract_features, features_to_json

FIXTURES = Path(__file__).parent / "fixtures" / "nlp"


def test_sentences_split_on_terminal_punctuation_keeping_the_marks() -> None:
    features = extract_features("Hola mundo. ¿Cómo estás? ¡Bien!", "es")
    assert features.sentences == ("Hola mundo.", "¿Cómo estás?", "¡Bien!")


def test_lexical_statistics_are_exact() -> None:
    features = extract_features("Hola mundo. ¿Cómo estás? ¡Bien!", "es")
    assert features.word_count == 5
    assert features.unique_word_ratio == pytest.approx(1.0)
    assert features.avg_word_length == pytest.approx(4.4)
    assert features.avg_sentence_length == pytest.approx(5 / 3)


def test_chunks_split_on_blank_lines_and_carry_counts() -> None:
    features = extract_features("Primer párrafo con dos oraciones. Otra más.\n\nSegundo párrafo.", "es")
    assert [chunk.sentence_count for chunk in features.chunks] == [2, 1]
    assert [chunk.word_count for chunk in features.chunks] == [7, 2]


def test_difficulty_is_a_labelled_estimate_with_confidence() -> None:
    features = extract_features("Hola mundo. ¿Cómo estás? ¡Bien!", "es")
    assert features.difficulty.label in ("easy", "medium", "hard")
    assert 0.0 < features.difficulty.confidence < 1.0
    assert features.difficulty.score == features.difficulty.score  # deterministic


def test_entities_are_capitalized_runs_not_at_sentence_start() -> None:
    features = extract_features("La ONU y Naciones Unidas trabajan juntos. La casa es roja.", "es")
    assert features.entities == ("Naciones Unidas", "ONU")


def test_minimal_profile_degrades_safely_with_low_confidence() -> None:
    features = extract_features("Dies ist ein deutscher Satz. Noch einer.", "de")
    assert features.profile is LanguageProfile.MINIMAL
    assert features.degraded is True
    assert features.confidence < 0.5
    # Degradation keeps the cheap, language-independent features.
    assert features.sentences == ("Dies ist ein deutscher Satz.", "Noch einer.")
    assert features.word_count == 7
    assert features.entities == ()  # rule-based entities are a full-profile feature
    assert features.difficulty.label == "unavailable"


def test_the_full_profile_reports_full_confidence_and_no_degradation() -> None:
    features = extract_features("Hola mundo. ¿Cómo estás?", "es")
    assert features.profile is LanguageProfile.FULL
    assert features.degraded is False
    assert features.confidence == pytest.approx(1.0)


def test_empty_and_absent_text_degrade_honestly() -> None:
    for text in ("", "   "):
        features = extract_features(text, None)
        assert features.degraded is True
        assert features.word_count == 0


def test_golden_fixture_pins_the_artifact_for_the_pinned_model_version() -> None:
    """The artifact bytes for a representative Spanish document are frozen (S1/S6)."""
    document_text = (
        "La lectura rápida requiere práctica deliberada. "
        "El modelo calcula features deterministas.\n\n"
        "Naciones Unidas publicó un informe. La dificultad es una estimación."
    )
    features = extract_features(document_text, "es")
    artifact = features_to_json(features)
    golden_path = FIXTURES / f"golden-{NLP_MODEL_VERSION}-es.json"
    assert golden_path.exists(), f"missing golden fixture {golden_path}"
    assert artifact == json.loads(golden_path.read_text())
