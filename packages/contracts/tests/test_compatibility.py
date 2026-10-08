#!/usr/bin/env python3
"""Tests for the OpenAPI compatibility comparator (package F0-03).

Standard library only, executed directly:

    python3 packages/contracts/tests/test_compatibility.py

`unittest discover` is deliberately not used: it requires the start directory to be an importable
package, which was verified to fail without an `__init__.py`. Running the file avoids packaging
machinery for a repository that has none yet.

These tests cover the acceptance criterion of F0-03: a breaking contract change fails unless the
contract version was explicitly bumped.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

TESTS_DIR = Path(__file__).resolve().parent
CONTRACTS_DIR = TESTS_DIR.parent
REPO_ROOT = CONTRACTS_DIR.parent.parent
FIXTURES_DIR = CONTRACTS_DIR / "fixtures"
COMPARATOR_PATH = REPO_ROOT / "scripts" / "check_openapi_compatibility.py"


def _load_comparator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("openapi_compatibility", COMPARATOR_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise RuntimeError(f"cannot load comparator from {COMPARATOR_PATH}")
    module = importlib.util.module_from_spec(spec)
    # Registering the module is required before execution: @dataclass resolves the defining module
    # through sys.modules, which does not yet contain it, and would fail with a None lookup.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


compat = _load_comparator()


def load_fixture(name: str) -> dict:
    """Load a fixture specification."""
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def messages(changes: list) -> str:
    """Flatten changes into a searchable string."""
    return " | ".join(f"{change.where}: {change.message}" for change in changes)


class ComparatorTests(unittest.TestCase):
    """The comparator must detect real breakage and must not cry wolf."""

    def setUp(self) -> None:
        self.base = load_fixture("base.json")
        self.breaking = load_fixture("breaking.json")
        self.compatible = load_fixture("compatible.json")

    def test_identical_documents_report_no_changes(self) -> None:
        report = compat.compare(self.base, self.base)
        self.assertEqual(report.breaking, [])
        self.assertEqual(report.compatible, [])

    def test_removed_operation_is_breaking(self) -> None:
        report = compat.compare(self.base, self.breaking)
        self.assertIn("operation removed", messages(report.breaking))
        self.assertIn("GET /api/v1/documents/{document_id}", messages(report.breaking))

    def test_removed_response_property_is_breaking(self) -> None:
        report = compat.compare(self.base, self.breaking)
        self.assertIn("schema Document.title: property removed", messages(report.breaking))

    def test_removed_enum_value_is_breaking(self) -> None:
        report = compat.compare(self.base, self.breaking)
        self.assertIn("enum value removed", messages(report.breaking))

    def test_new_required_request_property_is_breaking(self) -> None:
        report = compat.compare(self.base, self.breaking)
        self.assertIn("required request property added", messages(report.breaking))

    def test_compatible_change_reports_no_breakage(self) -> None:
        report = compat.compare(self.base, self.compatible)
        self.assertEqual(report.breaking, [], messages(report.breaking))

    def test_compatible_change_is_reported_as_compatible(self) -> None:
        report = compat.compare(self.base, self.compatible)
        flattened = messages(report.compatible)
        self.assertIn("path added", flattened)
        self.assertIn("optional parameter added", flattened)
        self.assertIn("property added", flattened)

    def test_enum_addition_in_response_is_a_warning_not_a_failure(self) -> None:
        widened = json.loads(json.dumps(self.base))
        widened["components"]["schemas"]["Document"]["properties"]["status"]["enum"].append("failed")
        report = compat.compare(self.base, widened)
        self.assertEqual(report.breaking, [], messages(report.breaking))
        self.assertIn("enum value added to a response", messages(report.warnings))

    def test_component_only_addition_is_a_warning_not_a_silent_compatible(self) -> None:
        # A schema compared outside any operation has no determinable direction, so an addition must
        # surface as a warning. Labelling it "compatible" would understate a request-side break.
        baseline = json.loads(json.dumps(self.base))
        baseline["components"]["schemas"]["Orphan"] = {"type": "object", "properties": {}}
        changed = json.loads(json.dumps(self.base))
        changed["components"]["schemas"]["Orphan"] = {
            "type": "object",
            "required": ["a"],
            "properties": {"a": {"type": "string"}},
        }
        report = compat.compare(baseline, changed)
        self.assertEqual(report.breaking, [], messages(report.breaking))
        self.assertIn("direction not determinable", messages(report.warnings))

    def test_required_property_added_in_request_body_is_breaking(self) -> None:
        strict = json.loads(json.dumps(self.base))
        strict["components"]["schemas"]["DocumentCreate"]["required"].append("source_format")
        strict["components"]["schemas"]["DocumentCreate"]["properties"]["source_format"] = {"type": "string"}
        report = compat.compare(self.base, strict)
        self.assertIn("required request property added", messages(report.breaking))


class VersionGateTests(unittest.TestCase):
    """Breaking changes pass only when the contract version moved."""

    def _run(self, candidate: dict) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            candidate_path = Path(tmp) / "candidate.json"
            candidate_path.write_text(json.dumps(candidate), encoding="utf-8")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = compat.main(
                    [
                        "--baseline-file",
                        str(FIXTURES_DIR / "base.json"),
                        "--candidate",
                        str(candidate_path),
                    ]
                )
            return code, buffer.getvalue()

    def test_breaking_change_without_version_bump_fails(self) -> None:
        code, output = self._run(load_fixture("breaking.json"))
        self.assertEqual(code, 1)
        self.assertIn("breaking change(s) with an unchanged contract version", output)

    def test_breaking_change_with_version_bump_passes(self) -> None:
        bumped = load_fixture("breaking.json")
        bumped["info"]["version"] = "0.1.0"
        code, output = self._run(bumped)
        self.assertEqual(code, 0)
        self.assertIn("accepted because the contract version moved", output)

    def test_compatible_change_without_version_bump_passes(self) -> None:
        code, output = self._run(load_fixture("compatible.json"))
        self.assertEqual(code, 0)
        self.assertIn("no breaking changes", output)

    def test_blind_spots_are_always_printed(self) -> None:
        # A silent false negative is worse than an acknowledged blind spot, so the check must state
        # what it cannot see on every run.
        _, output = self._run(load_fixture("compatible.json"))
        self.assertIn("Not detected by this check", output)
        self.assertIn("oneOf / anyOf / allOf", output)

    def test_composition_change_is_reported_as_a_warning(self) -> None:
        with_composition = load_fixture("compatible.json")
        with_composition["components"]["schemas"]["DocumentPage"]["properties"]["items"] = {
            "oneOf": [{"$ref": "#/components/schemas/Document"}]
        }
        report = compat.compare(load_fixture("base.json"), with_composition)
        self.assertEqual(report.breaking, [], messages(report.breaking))
        self.assertIn("composition is not compared", messages(report.warnings))


class BootstrapTests(unittest.TestCase):
    """A missing baseline is not a failure: it is the first contract in the repository."""

    def test_missing_baseline_ref_is_reported_as_bootstrap(self) -> None:
        buffer = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            candidate_path = Path(tmp) / "candidate.json"
            candidate_path.write_text(json.dumps(load_fixture("base.json")), encoding="utf-8")
            with contextlib.redirect_stdout(buffer):
                code = compat.main(
                    [
                        "--baseline-ref",
                        "refs/heads/does-not-exist-anywhere",
                        "--candidate",
                        str(candidate_path),
                    ]
                )
        self.assertEqual(code, 0)
        self.assertIn("nothing to compare against", buffer.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
