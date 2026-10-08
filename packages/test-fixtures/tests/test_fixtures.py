#!/usr/bin/env python3
"""Fixture package tests (package F0-05).

Standard library only, executed directly:

    python3 packages/test-fixtures/tests/test_fixtures.py

`unittest discover` is not used: it requires the start directory to be an importable package, which this
package is not and does not need to be.

These tests are the verification the plan names for F0-05: a fixture inventory test, licence and
provenance field validation, and secret and PII scans. They also test the schema validator and the two
scanners, because a check that cannot fail is not a check.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PACKAGE_ROOT.parent.parent
FIXTURES_ROOT = PACKAGE_ROOT / "fixtures"

# The package directory is not importable by name (it contains a hyphen, like every other path in this
# repository), so it is placed on the path explicitly. The same directory is declared in mypy.ini.
for extra in (str(PACKAGE_ROOT), str(PACKAGE_ROOT / "tools")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import build_manifest  # noqa: E402
import builders  # noqa: E402
import generate_fixtures  # noqa: E402
import validators  # noqa: E402

MANIFEST = json.loads((PACKAGE_ROOT / "manifest.json").read_text(encoding="utf-8"))
TAXONOMY = json.loads((PACKAGE_ROOT / "taxonomy.json").read_text(encoding="utf-8"))
MANIFEST_SCHEMA = json.loads((PACKAGE_ROOT / "schema" / "manifest.schema.json").read_text(encoding="utf-8"))
TAXONOMY_SCHEMA = json.loads((PACKAGE_ROOT / "schema" / "taxonomy.schema.json").read_text(encoding="utf-8"))
GOLDEN_PATH = PACKAGE_ROOT / "golden" / "example-minimal.json"


def normalize(text: str) -> str:
    """Mirror the documented normalisation, so the tests read the same text the format indexes."""
    return builders.normalize_newlines(text)


class SchemaValidatorTests(unittest.TestCase):
    """The validator must fail on what it cannot enforce, or the schema is decoration."""

    def test_valid_instance_passes(self) -> None:
        schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}
        self.assertEqual(validators.validate({"a": "x"}, schema), [])

    def test_missing_required_property_is_reported(self) -> None:
        schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}
        errors = validators.validate({}, schema)
        self.assertTrue(any("missing required property 'a'" in error for error in errors), errors)

    def test_wrong_type_is_reported(self) -> None:
        errors = validators.validate({"a": 1}, {"type": "object", "properties": {"a": {"type": "string"}}})
        self.assertTrue(any("expected string" in error for error in errors), errors)

    def test_boolean_is_not_an_integer(self) -> None:
        # bool subclasses int in Python, so this is a real trap rather than a theoretical one.
        errors = validators.validate({"a": True}, {"type": "object", "properties": {"a": {"type": "integer"}}})
        self.assertTrue(any("expected integer" in error for error in errors), errors)

    def test_unexpected_property_is_reported(self) -> None:
        schema = {"type": "object", "additionalProperties": False, "properties": {"a": {"type": "string"}}}
        errors = validators.validate({"a": "x", "b": "y"}, schema)
        self.assertTrue(any("unexpected property 'b'" in error for error in errors), errors)

    def test_enum_violation_is_reported(self) -> None:
        errors = validators.validate("c", {"type": "string", "enum": ["a", "b"]})
        self.assertTrue(any("is not one of" in error for error in errors), errors)

    def test_unsupported_keyword_is_an_error_not_a_silent_pass(self) -> None:
        # The whole point: a schema must not be able to state a rule this validator ignores.
        errors = validators.validate("not-an-email", {"type": "string", "format": "email"})
        self.assertTrue(any("does not implement" in error for error in errors), errors)

    def test_local_ref_is_resolved(self) -> None:
        schema = {
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/thing"}},
            "$defs": {"thing": {"type": "string", "minLength": 2}},
        }
        self.assertEqual(validators.validate({"a": "xy"}, schema), [])
        self.assertTrue(validators.validate({"a": "x"}, schema))


class SchemaSelfTests(unittest.TestCase):
    """Both shipped schemas must stay inside the enforced subset."""

    def test_manifest_schema_uses_only_supported_keywords(self) -> None:
        errors = validators.validate(MANIFEST, MANIFEST_SCHEMA)
        self.assertEqual(errors, [], errors)

    def test_taxonomy_schema_uses_only_supported_keywords(self) -> None:
        errors = validators.validate(TAXONOMY, TAXONOMY_SCHEMA)
        self.assertEqual(errors, [], errors)


class ManifestInventoryTests(unittest.TestCase):
    """The acceptance criterion: every fixture has provenance and an expected outcome."""

    def test_manifest_matches_the_schema(self) -> None:
        errors = validators.validate(MANIFEST, MANIFEST_SCHEMA)
        self.assertEqual(errors, [], errors)

    def test_manifest_has_not_drifted(self) -> None:
        # The manifest is generated, so a hand-edited digest is caught here rather than believed.
        committed = (PACKAGE_ROOT / "manifest.json").read_text(encoding="utf-8")
        self.assertEqual(committed, build_manifest.canonical_json(build_manifest.build_manifest()))

    def test_fixture_ids_are_unique(self) -> None:
        ids = [entry["id"] for entry in MANIFEST["fixtures"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_declared_fixture_exists(self) -> None:
        for entry in MANIFEST["fixtures"]:
            self.assertTrue((PACKAGE_ROOT / entry["path"]).is_file(), entry["path"])

    def test_every_declared_digest_and_size_match_the_file(self) -> None:
        for entry in MANIFEST["fixtures"]:
            raw = (PACKAGE_ROOT / entry["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"], entry["id"])
            self.assertEqual(len(raw), entry["size_bytes"], entry["id"])

    def test_every_fixture_declares_provenance_and_expected_outcome(self) -> None:
        required = {"origin", "author", "license", "created", "recipe", "contains_private_data"}
        for entry in MANIFEST["fixtures"]:
            provenance = entry["provenance"]
            self.assertEqual(set(provenance), required, entry["id"])
            self.assertTrue(provenance["recipe"].strip(), entry["id"])
            self.assertEqual(provenance["license"], "CC0-1.0", entry["id"])
            self.assertFalse(provenance["contains_private_data"], entry["id"])
            self.assertIn(
                entry["expected_policy_outcome"],
                {"accepted", "accepted_after_sanitization", "rejected"},
                entry["id"],
            )

    def test_every_fixture_file_is_declared(self) -> None:
        # The other direction: a file in the tree that the manifest does not know about is a fixture
        # nobody reviewed, which is exactly what the inventory exists to prevent.
        declared = {(PACKAGE_ROOT / entry["path"]).resolve() for entry in MANIFEST["fixtures"]}
        on_disk = {path.resolve() for path in FIXTURES_ROOT.rglob("*") if path.is_file()}
        self.assertEqual(on_disk - declared, set(), "undeclared fixture files")


class TaxonomyTests(unittest.TestCase):
    """Coverage claims must be checkable, including the classes that are not committed."""

    def test_taxonomy_matches_the_schema(self) -> None:
        errors = validators.validate(TAXONOMY, TAXONOMY_SCHEMA)
        self.assertEqual(errors, [], errors)

    def test_class_ids_are_unique(self) -> None:
        ids = [entry["id"] for entry in TAXONOMY["classes"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_uncommitted_class_has_a_recipe(self) -> None:
        # The plan's risk note: binary fixtures stay out of history, but the recipe must be documented.
        for entry in TAXONOMY["classes"]:
            if not entry["committed"]:
                self.assertIn("recipe", entry, entry["id"])
                self.assertTrue(entry["recipe"].strip(), entry["id"])

    def test_every_committed_class_has_a_fixture(self) -> None:
        # A committed class with no fixture is a coverage claim with nothing behind it.
        referenced = {name for entry in MANIFEST["fixtures"] for name in entry["taxonomy"]}
        for entry in TAXONOMY["classes"]:
            if entry["committed"]:
                self.assertIn(entry["id"], referenced, f"committed class with no fixture: {entry['id']}")

    def test_fixtures_only_reference_known_classes(self) -> None:
        known = {entry["id"] for entry in TAXONOMY["classes"]}
        for entry in MANIFEST["fixtures"]:
            for name in entry["taxonomy"]:
                self.assertIn(name, known, f"{entry['id']} references unknown class {name}")

    def test_fixtures_do_not_reference_uncommitted_classes(self) -> None:
        uncommitted = {entry["id"] for entry in TAXONOMY["classes"] if not entry["committed"]}
        for entry in MANIFEST["fixtures"]:
            overlap = uncommitted.intersection(entry["taxonomy"])
            self.assertEqual(overlap, set(), f"{entry['id']} references uncommitted class(es) {overlap}")


class ContentScanTests(unittest.TestCase):
    """No real or private data, and no credentials."""

    def test_no_fixture_contains_personal_data(self) -> None:
        for entry in MANIFEST["fixtures"]:
            text = (PACKAGE_ROOT / entry["path"]).read_text(encoding="utf-8", errors="replace")
            findings = validators.scan_pii(text)
            self.assertEqual(findings, [], f"{entry['id']}: {findings}")

    def test_no_fixture_contains_a_credential(self) -> None:
        for entry in MANIFEST["fixtures"]:
            text = (PACKAGE_ROOT / entry["path"]).read_text(encoding="utf-8", errors="replace")
            findings = validators.scan_secrets(text)
            self.assertEqual(findings, [], f"{entry['id']}: {findings}")

    def test_fixtures_reference_only_reserved_domains(self) -> None:
        # Nothing in this tree may point at a host that could actually answer.
        import re

        hosts = set()
        for entry in MANIFEST["fixtures"]:
            text = (PACKAGE_ROOT / entry["path"]).read_text(encoding="utf-8", errors="replace")
            hosts.update(re.findall(r"https?://([A-Za-z0-9.-]+)", text))
        for host in sorted(hosts):
            self.assertTrue(host.endswith(".invalid"), f"{host} is not a reserved domain")


class ScannerSelfTests(unittest.TestCase):
    """The scanners must be able to fail, or the scans above prove nothing."""

    def test_pii_scanner_detects_an_email(self) -> None:
        self.assertIn("email", {rule for rule, _ in validators.scan_pii("Write to a.person@example.com.")})

    def test_pii_scanner_detects_a_long_digit_run(self) -> None:
        rules = {rule for rule, _ in validators.scan_pii("Account 123456789012 is closed.")}
        self.assertIn("long-digit-run", rules)

    def test_pii_scanner_detects_a_grouped_identifier(self) -> None:
        rules = {rule for rule, _ in validators.scan_pii("Number 123-45-6789.")}
        self.assertIn("grouped-digits", rules)

    def test_pii_scanner_is_quiet_on_ordinary_prose(self) -> None:
        self.assertEqual(validators.scan_pii("A sentence about reading, with numbers 1 and 2000."), [])

    def test_secret_scanner_detects_an_aws_key(self) -> None:
        rules = {rule for rule, _ in validators.scan_secrets("key = AKIAIOSFODNN7EXAMPLE")}
        self.assertIn("aws-access-key", rules)

    def test_secret_scanner_detects_a_private_key_block(self) -> None:
        rules = {rule for rule, _ in validators.scan_secrets("-----BEGIN RSA PRIVATE KEY-----")}
        self.assertIn("private-key-block", rules)

    def test_secret_scanner_detects_a_high_entropy_string(self) -> None:
        sample = "kR8vQ2mZ9xT4pL7wN1sD6fH3jB5cG0yA2uE8iO4q"
        rules = {rule for rule, _ in validators.scan_secrets(f"token={sample}")}
        self.assertIn("high-entropy-string", rules)

    def test_secret_scanner_is_quiet_on_repetitive_text(self) -> None:
        self.assertEqual(validators.scan_secrets("a" * 200), [])


class GoldenFormatTests(unittest.TestCase):
    """The format is verified by traceability, not just by shape."""

    # Declared at class level so the type checker can see them: they are assigned in setUpClass, which
    # runs after the class body and is invisible to static analysis otherwise.
    golden: dict
    text: str
    nodes: dict[str, dict]

    @classmethod
    def setUpClass(cls) -> None:
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        raw = (PACKAGE_ROOT / cls.golden["source"]["path"]).read_bytes()
        cls.text = normalize(raw.decode("utf-8"))
        cls.nodes = {node["id"]: node for node in cls.golden["nodes"]}

    def test_format_version_is_one(self) -> None:
        self.assertEqual(self.golden["format_version"], 1)

    def test_source_digest_matches_the_fixture(self) -> None:
        raw = (PACKAGE_ROOT / self.golden["source"]["path"]).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), self.golden["source"]["sha256"])
        self.assertEqual(len(raw), self.golden["source"]["size_bytes"])

    def test_token_indices_are_contiguous_from_zero(self) -> None:
        indices = [token["index"] for token in self.golden["tokens"]]
        self.assertEqual(indices, list(range(len(indices))))

    def test_every_token_names_an_existing_node(self) -> None:
        for token in self.golden["tokens"]:
            self.assertIn(token["node_id"], self.nodes, token["text"])

    def test_every_token_text_matches_its_source_span(self) -> None:
        # The invariant that makes the format traceable at all.
        for token in self.golden["tokens"]:
            span = token["source"]
            self.assertEqual(self.text[span["start"] : span["end"]], token["text"], token["text"])

    def test_every_node_text_matches_its_source_span(self) -> None:
        for node in self.golden["nodes"]:
            span = node["source"]
            self.assertEqual(self.text[span["start"] : span["end"]], node["text"], node["id"])

    def test_node_spans_are_ordered_and_do_not_overlap(self) -> None:
        previous_end = -1
        for node in self.golden["nodes"]:
            self.assertGreaterEqual(node["source"]["start"], previous_end, node["id"])
            previous_end = node["source"]["end"]

    def test_every_span_lies_within_the_text(self) -> None:
        for item in [*self.golden["nodes"], *self.golden["tokens"]]:
            self.assertGreaterEqual(item["source"]["start"], 0)
            self.assertLessEqual(item["source"]["end"], len(self.text))

    def test_tokens_are_in_source_order(self) -> None:
        starts = [token["source"]["start"] for token in self.golden["tokens"]]
        self.assertEqual(starts, sorted(starts))

    def test_golden_has_not_drifted(self) -> None:
        committed = GOLDEN_PATH.read_text(encoding="utf-8")
        self.assertEqual(committed, builders.canonical_json(builders.build_example()))


class GeneratorTests(unittest.TestCase):
    """Generated fixtures must be reproducible from their committed recipe."""

    def test_generated_fixtures_match_their_recipe(self) -> None:
        for name, payload in generate_fixtures.FILES.items():
            path = FIXTURES_ROOT / "txt" / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(path.read_bytes(), payload, name)

    def test_every_declared_generated_fixture_has_a_recipe_entry(self) -> None:
        generated = {
            entry["path"].split("/")[-1]
            for entry in MANIFEST["fixtures"]
            if entry["provenance"]["origin"] == "generated"
        }
        self.assertEqual(generated - set(generate_fixtures.FILES), set(), "generated fixture with no recipe")

    def test_byte_sensitive_fixtures_are_protected_from_git_normalisation(self) -> None:
        # CRLF, BOM, NUL, and invalid UTF-8 only mean something if git hands them back unchanged.
        try:
            result = subprocess.run(
                [
                    "git",
                    "check-attr",
                    "text",
                    "--",
                    str(FIXTURES_ROOT.relative_to(REPO_ROOT) / "txt" / "crlf-newlines.txt"),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError):  # pragma: no cover - git is required
            self.skipTest("git is not available")
        self.assertIn("text: unset", result.stdout, result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
