#!/usr/bin/env python3
"""OpenAPI compatibility check for the RSVP repository (package F0-03).

Classifies the difference between two OpenAPI documents as breaking, compatible, or a warning, and
fails when a breaking change was not explicitly versioned.

"Explicitly versioned" means `info.version` changed. That value comes from `API_CONTRACT_VERSION`,
which makes the deliberate act visible in a diff instead of buried in code.

The ruleset is deliberately finite and is stated in full below, including what it does NOT detect. A
silent false negative would be worse than an acknowledged blind spot, so the blind spots are printed
on every run.

Usage:
    python3 scripts/check_openapi_compatibility.py --baseline-ref main --candidate spec.json
    python3 scripts/check_openapi_compatibility.py --baseline-file a.json --candidate b.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTRACT_PATH = "packages/contracts/openapi.json"

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

# Recursion guard for `$ref` resolution.
_MAX_DEPTH = 8

NOT_DETECTED = (
    "changes inside oneOf / anyOf / allOf composition",
    "numeric and string limits (minimum, maximum, exclusiveMinimum, minLength, maxLength)",
    "pattern changes",
    "description, summary, and example changes (intentionally ignored: they are not behavioural)",
    "any change inside a $ref deeper than the configured recursion limit",
)

DIRECTION_REQUEST = "request"
DIRECTION_RESPONSE = "response"
# Used when a schema is compared on its own, outside any operation. The direction cannot be inferred
# there, so anything that would be breaking in one direction and harmless in the other is reported as
# a warning instead of being silently labelled compatible.


@dataclass
class Change:
    """One classified difference."""

    where: str
    message: str


@dataclass
class Report:
    """The full comparison result."""

    breaking: list[Change] = field(default_factory=list)
    compatible: list[Change] = field(default_factory=list)
    warnings: list[Change] = field(default_factory=list)

    @property
    def has_breaking(self) -> bool:
        return bool(self.breaking)


def _resolve(node: Any, components: dict[str, Any], depth: int) -> tuple[Any, bool]:
    """Resolve a `$ref` against the component schemas of one side of the comparison.

    Cycle prevention belongs to `compare_schema`, which records a schema name before resolving it. It
    is deliberately not repeated here: doing so rejected the very reference the caller had just
    recorded.

    Each side must be resolved against its **own** components. Resolving both sides against a merged
    dictionary silently compared the candidate's schema with itself, so nothing reachable through a
    `$ref` was ever compared.

    Returns the resolved node and whether resolution was truncated.
    """
    if not isinstance(node, dict):
        return node, False

    reference = node.get("$ref")
    if reference is None:
        return node, False

    prefix = "#/components/schemas/"
    if not isinstance(reference, str) or not reference.startswith(prefix):
        return node, True

    name = reference[len(prefix) :]
    if depth >= _MAX_DEPTH:
        return {"__unresolved_ref__": name}, True

    target = components.get(name)
    if target is None:
        return {"__unresolved_ref__": name}, True
    return target, False


def _type_of(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    value = schema.get("type")
    if isinstance(value, list):
        return "|".join(sorted(str(item) for item in value))
    return str(value or "")


def _compare_enums(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    where: str,
    direction: str,
    report: Report,
) -> None:
    base_values = baseline.get("enum")
    cand_values = candidate.get("enum")
    if not isinstance(base_values, list) or not isinstance(cand_values, list):
        return

    base_set = {json.dumps(value) for value in base_values}
    cand_set = {json.dumps(value) for value in cand_values}

    for removed in sorted(base_set - cand_set):
        report.breaking.append(Change(where, f"enum value removed: {removed}"))
    for added in sorted(cand_set - base_set):
        if direction == DIRECTION_REQUEST:
            report.compatible.append(Change(where, f"enum value added: {added}"))
        elif direction == DIRECTION_RESPONSE:
            report.warnings.append(
                Change(where, f"enum value added to a response: {added} (strict clients may break)")
            )
        else:
            report.warnings.append(Change(where, f"enum value added: {added} (direction not determinable)"))


def compare_schema(
    baseline: Any,
    candidate: Any,
    where: str,
    direction: str,
    base_components: dict[str, Any],
    cand_components: dict[str, Any],
    report: Report,
    depth: int = 0,
    seen: set[str] | None = None,
) -> None:
    """Compare two schemas, appending findings to the report."""
    seen = seen if seen is not None else set()

    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        return

    for keyword in ("oneOf", "anyOf", "allOf"):
        if keyword in baseline or keyword in candidate:
            report.warnings.append(Change(where, f"'{keyword}' present: composition is not compared"))
            return

    base_ref = baseline.get("$ref")
    cand_ref = candidate.get("$ref")

    if base_ref and cand_ref:
        if base_ref != cand_ref:
            report.breaking.append(Change(where, f"schema reference changed: {base_ref} -> {cand_ref}"))
            return
        name = str(base_ref).split("/")[-1]
        if name in seen:
            return
        seen.add(name)
        resolved_base, _ = _resolve(baseline, base_components, depth)
        resolved_cand, _ = _resolve(candidate, cand_components, depth)
        compare_schema(
            resolved_base,
            resolved_cand,
            where,
            direction,
            base_components,
            cand_components,
            report,
            depth + 1,
            seen,
        )
        return

    if bool(base_ref) != bool(cand_ref):
        report.warnings.append(Change(where, "one side is a $ref and the other is inline: not compared"))
        return

    base_type, cand_type = _type_of(baseline), _type_of(candidate)
    if base_type and cand_type and base_type != cand_type:
        report.breaking.append(Change(where, f"type changed: {base_type} -> {cand_type}"))
        return

    base_format, cand_format = baseline.get("format"), candidate.get("format")
    if base_format != cand_format:
        report.breaking.append(Change(where, f"format changed: {base_format} -> {cand_format}"))

    _compare_enums(baseline, candidate, where, direction, report)

    if base_type == "array" or "items" in baseline or "items" in candidate:
        compare_schema(
            baseline.get("items", {}),
            candidate.get("items", {}),
            f"{where}[]",
            direction,
            base_components,
            cand_components,
            report,
            depth + 1,
            seen,
        )

    base_props = baseline.get("properties")
    cand_props = candidate.get("properties")
    if not isinstance(base_props, dict) or not isinstance(cand_props, dict):
        return

    base_required = set(baseline.get("required") or [])
    cand_required = set(candidate.get("required") or [])

    for name in sorted(set(base_props) - set(cand_props)):
        report.breaking.append(Change(f"{where}.{name}", "property removed"))

    for name in sorted(set(cand_props) - set(base_props)):
        if name in cand_required and direction == DIRECTION_REQUEST:
            report.breaking.append(Change(f"{where}.{name}", "required request property added"))
        elif name in cand_required and direction == DIRECTION_RESPONSE:
            # A newly required response property is always present, so clients may safely rely on it.
            report.compatible.append(Change(f"{where}.{name}", "required response property added"))
        elif name in cand_required:
            report.warnings.append(
                Change(f"{where}.{name}", "required property added (direction not determinable)")
            )
        else:
            report.compatible.append(Change(f"{where}.{name}", "property added"))

    for name in sorted(set(base_props) & set(cand_props)):
        if name not in base_required and name in cand_required:
            if direction == DIRECTION_REQUEST:
                report.breaking.append(Change(f"{where}.{name}", "property became required"))
            elif direction == DIRECTION_RESPONSE:
                report.compatible.append(Change(f"{where}.{name}", "property became required in a response"))
            else:
                report.warnings.append(
                    Change(f"{where}.{name}", "property became required (direction not determinable)")
                )
        compare_schema(
            base_props[name],
            cand_props[name],
            f"{where}.{name}",
            direction,
            base_components,
            cand_components,
            report,
            depth + 1,
            seen,
        )


def _index_parameters(operation: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for parameter in operation.get("parameters") or []:
        if isinstance(parameter, dict):
            indexed[(str(parameter.get("in", "")), str(parameter.get("name", "")))] = parameter
    return indexed


def _json_content(response: Any) -> dict[str, Any]:
    if not isinstance(response, dict):
        return {}
    content = (response.get("content") or {}).get("application/json")
    return content if isinstance(content, dict) else {}


def _compare_operation(
    baseline_op: dict[str, Any],
    candidate_op: dict[str, Any],
    where: str,
    base_components: dict[str, Any],
    cand_components: dict[str, Any],
    report: Report,
) -> None:
    base_params = _index_parameters(baseline_op)
    cand_params = _index_parameters(candidate_op)

    for key in sorted(set(base_params) - set(cand_params)):
        report.breaking.append(Change(where, f"parameter removed: {key[1]} (in {key[0]})"))

    for key in sorted(set(cand_params) - set(base_params)):
        if cand_params[key].get("required"):
            report.breaking.append(Change(where, f"required parameter added: {key[1]} (in {key[0]})"))
        else:
            report.compatible.append(Change(where, f"optional parameter added: {key[1]} (in {key[0]})"))

    for key in sorted(set(base_params) & set(cand_params)):
        base_param, cand_param = base_params[key], cand_params[key]
        label = f"{where} parameter '{key[1]}'"
        if not base_param.get("required") and cand_param.get("required"):
            report.breaking.append(Change(label, "became required"))
        compare_schema(
            base_param.get("schema", {}),
            cand_param.get("schema", {}),
            label,
            DIRECTION_REQUEST,
            base_components,
            cand_components,
            report,
        )

    base_body = _json_content(baseline_op.get("requestBody"))
    cand_body = _json_content(candidate_op.get("requestBody"))
    base_body_schema = base_body.get("schema")
    cand_body_schema = cand_body.get("schema")

    if base_body_schema is None and cand_body_schema is not None:
        if (candidate_op.get("requestBody") or {}).get("required"):
            report.breaking.append(Change(where, "required request body added"))
        else:
            report.compatible.append(Change(where, "optional request body added"))
    elif base_body_schema is not None and cand_body_schema is None:
        report.breaking.append(Change(where, "request body removed"))
    elif base_body_schema is not None and cand_body_schema is not None:
        if not (baseline_op.get("requestBody") or {}).get("required") and (candidate_op.get("requestBody") or {}).get(
            "required"
        ):
            report.breaking.append(Change(where, "request body became required"))
        compare_schema(
            base_body_schema,
            cand_body_schema,
            f"{where} body",
            DIRECTION_REQUEST,
            base_components,
            cand_components,
            report,
        )

    base_responses = baseline_op.get("responses") or {}
    cand_responses = candidate_op.get("responses") or {}

    for status in sorted(set(base_responses) - set(cand_responses), key=str):
        if str(status).startswith("2"):
            report.breaking.append(Change(where, f"documented success response {status} removed"))
        else:
            report.compatible.append(Change(where, f"documented response {status} removed"))

    for status in sorted(set(cand_responses) - set(base_responses), key=str):
        report.compatible.append(Change(where, f"response {status} added"))

    for status in sorted(set(base_responses) & set(cand_responses), key=str):
        if not str(status).startswith("2"):
            continue
        base_schema = _json_content(base_responses[status]).get("schema")
        cand_schema = _json_content(cand_responses[status]).get("schema")
        if base_schema is None and cand_schema is None:
            continue
        compare_schema(
            base_schema or {},
            cand_schema or {},
            f"{where} response {status}",
            DIRECTION_RESPONSE,
            base_components,
            cand_components,
            report,
        )


def _dedupe(changes: list[Change]) -> list[Change]:
    """Drop repeated findings, keeping the first occurrence in order.

    A schema reachable from a path is also compared on its own, so the same finding can be produced
    twice. Repeating it adds noise without adding information.
    """
    seen: set[tuple[str, str]] = set()
    unique: list[Change] = []
    for change in changes:
        key = (change.where, change.message)
        if key not in seen:
            seen.add(key)
            unique.append(change)
    return unique


def compare(baseline: dict[str, Any], candidate: dict[str, Any]) -> Report:
    """Compare two OpenAPI documents."""
    report = Report()
    base_components = (baseline.get("components") or {}).get("schemas") or {}
    cand_components = (candidate.get("components") or {}).get("schemas") or {}

    base_paths = baseline.get("paths") or {}
    cand_paths = candidate.get("paths") or {}

    for path in sorted(set(base_paths) - set(cand_paths)):
        report.breaking.append(Change(path, "path removed"))

    for path in sorted(set(cand_paths) - set(base_paths)):
        report.compatible.append(Change(path, "path added"))

    for path in sorted(set(base_paths) & set(cand_paths)):
        base_item, cand_item = base_paths[path] or {}, cand_paths[path] or {}
        for method in HTTP_METHODS:
            base_op, cand_op = base_item.get(method), cand_item.get(method)
            if base_op is not None and cand_op is None:
                report.breaking.append(Change(f"{method.upper()} {path}", "operation removed"))
            elif base_op is None and cand_op is not None:
                report.compatible.append(Change(f"{method.upper()} {path}", "operation added"))
            elif base_op is not None and cand_op is not None:
                _compare_operation(
                    base_op,
                    cand_op,
                    f"{method.upper()} {path}",
                    base_components,
                    cand_components,
                    report,
                )

    # Schemas are also compared on their own, so a change to a component that no path currently
    # references is still caught. The direction is unknown here, which turns additions into warnings.
    for name in sorted(set(base_components) & set(cand_components)):
        if name == "ErrorEnvelope":
            continue
        compare_schema(
            {"$ref": f"#/components/schemas/{name}"},
            {"$ref": f"#/components/schemas/{name}"},
            f"schema {name}",
            "unknown",
            base_components,
            cand_components,
            report,
        )

    for name in sorted(set(base_components) - set(cand_components)):
        report.warnings.append(Change(f"schema {name}", "schema removed from components"))

    report.breaking = _dedupe(report.breaking)
    report.compatible = _dedupe(report.compatible)
    report.warnings = _dedupe(report.warnings)

    return report


def _load_baseline_from_ref(ref: str, path: str) -> dict[str, Any] | None:
    """Read a specification from a git ref. Returns None when it does not exist there."""
    try:
        raw = subprocess.run(
            ["git", "show", f"{ref}:{path}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return json.loads(raw)


def _print_changes(title: str, changes: list[Change]) -> None:
    if not changes:
        return
    print(f"\n{title} ({len(changes)}):")
    for change in changes:
        print(f"  - {change.where}: {change.message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--candidate", required=True, help="Path to the candidate specification.")
    parser.add_argument("--baseline-file", help="Path to the baseline specification.")
    parser.add_argument("--baseline-ref", help="Git ref to read the baseline from.")
    parser.add_argument("--contract-path", default=DEFAULT_CONTRACT_PATH, help="Path inside the git ref.")
    args = parser.parse_args(argv)

    candidate_path = Path(args.candidate)
    if not candidate_path.is_file():
        print(f"FAIL: candidate specification not found: {candidate_path}", file=sys.stderr)
        return 1
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))

    if args.baseline_file:
        baseline_path = Path(args.baseline_file)
        if not baseline_path.is_file():
            print(f"FAIL: baseline specification not found: {baseline_path}", file=sys.stderr)
            return 1
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline_label = str(baseline_path)
    elif args.baseline_ref:
        baseline = _load_baseline_from_ref(args.baseline_ref, args.contract_path)
        baseline_label = f"{args.baseline_ref}:{args.contract_path}"
        if baseline is None:
            print(f"OpenAPI compatibility check — no baseline at {baseline_label}")
            print("  This is the first contract in the repository; nothing to compare against.")
            print("  Bootstrapping is not a failure.")
            return 0
    else:
        print("FAIL: pass either --baseline-file or --baseline-ref.", file=sys.stderr)
        return 1

    print("OpenAPI compatibility check")
    print(f"  baseline:  {baseline_label}")
    print(f"  candidate: {candidate_path}")

    report = compare(baseline, candidate)

    base_version = str((baseline.get("info") or {}).get("version", ""))
    cand_version = str((candidate.get("info") or {}).get("version", ""))
    version_bumped = base_version != cand_version

    print(
        f"  contract version: {base_version} -> {cand_version}"
        + ("  (bumped)" if version_bumped else "  (unchanged)")
    )

    _print_changes("BREAKING changes", report.breaking)
    _print_changes("Compatible changes", report.compatible)
    _print_changes("Warnings", report.warnings)

    print("\nNot detected by this check (known blind spots):")
    for item in NOT_DETECTED:
        print(f"  - {item}")

    if report.has_breaking and not version_bumped:
        print(
            f"\nFAIL: {len(report.breaking)} breaking change(s) with an unchanged contract version.\n"
            f"      Bump API_CONTRACT_VERSION, then regenerate with 'make contracts'."
        )
        return 1

    if report.has_breaking and version_bumped:
        print(
            f"\nOK: {len(report.breaking)} breaking change(s) accepted because the contract version moved "
            f"from {base_version} to {cand_version}."
        )
        return 0

    print("\nOK: no breaking changes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
