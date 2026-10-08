"""Validation helpers for the fixture package (package F0-05).

Standard library only. The same constraint as every other check in this repository: a fixture layer that
needs a third-party library to be trusted is a fixture layer with an untested dependency.

Three jobs:

- `validate` checks a manifest or taxonomy document against a JSON Schema. It supports a declared subset
  of keywords and **fails on any keyword it does not implement**, so a schema can never contain a rule
  that is silently unenforced. A schema that looks enforced and is not would be worse than no schema.
- `scan_pii` looks for personal data in fixture content. Heuristic, with stated limits.
- `scan_secrets` looks for credentials in fixture content. Heuristic, with stated limits.
"""

from __future__ import annotations

import math
import re
from typing import Any

# --------------------------------------------------------------------------------------------------
# JSON Schema, declared subset
# --------------------------------------------------------------------------------------------------

# Assertion keywords this validator implements. Anything else is an error, not a silent no-op.
SUPPORTED_KEYWORDS = frozenset(
    {
        "type",
        "required",
        "properties",
        "additionalProperties",
        "enum",
        "pattern",
        "items",
        "minItems",
        "minLength",
        "minimum",
        "$ref",
    }
)

# Metadata keywords, which describe rather than assert, and are therefore allowed and ignored.
METADATA_KEYWORDS = frozenset({"$schema", "$id", "title", "description", "$defs"})

TYPE_CHECKS: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "null": type(None),
}


def _type_matches(instance: Any, expected: str) -> bool:
    checker = TYPE_CHECKS.get(expected)
    if checker is None:
        return False
    # bool is a subclass of int in Python, so it would satisfy integer and number without this guard.
    if expected in {"integer", "number"} and isinstance(instance, bool):
        return False
    return isinstance(instance, checker)


def _check_keywords(schema: dict[str, Any], path: str, errors: list[str]) -> None:
    for keyword in schema:
        if keyword not in SUPPORTED_KEYWORDS and keyword not in METADATA_KEYWORDS:
            errors.append(
                f"{path}: schema uses keyword {keyword!r}, which this validator does not implement. "
                f"Either extend validators.SUPPORTED_KEYWORDS or stop using the keyword."
            )


def _resolve_ref(reference: str, root: dict[str, Any]) -> dict[str, Any]:
    prefix = "#/"
    if not reference.startswith(prefix):
        raise ValueError(f"only local references are supported, got {reference!r}")
    node: Any = root
    for part in reference[len(prefix) :].split("/"):
        if not isinstance(node, dict) or part not in node:
            raise ValueError(f"cannot resolve {reference!r}")
        node = node[part]
    if not isinstance(node, dict):
        raise ValueError(f"{reference!r} does not point at a schema object")
    return node


def _validate(instance: Any, schema: dict[str, Any], root: dict[str, Any], path: str, errors: list[str]) -> None:
    _check_keywords(schema, path, errors)

    if "$ref" in schema:
        _validate(instance, _resolve_ref(str(schema["$ref"]), root), root, path, errors)
        return

    if "type" in schema:
        expected = schema["type"]
        if isinstance(expected, list):
            if not any(_type_matches(instance, item) for item in expected):
                errors.append(f"{path}: expected one of {expected}, got {type(instance).__name__}")
                return
        elif not _type_matches(instance, str(expected)):
            errors.append(f"{path}: expected {expected}, got {type(instance).__name__}")
            return

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} is not one of {schema['enum']}")

    if "pattern" in schema and isinstance(instance, str) and not re.fullmatch(str(schema["pattern"]), instance):
        errors.append(f"{path}: value {instance!r} does not match {schema['pattern']!r}")

    if "minLength" in schema and isinstance(instance, str) and len(instance) < int(schema["minLength"]):
        errors.append(f"{path}: shorter than minLength {schema['minLength']}")

    if (
        "minimum" in schema
        and isinstance(instance, (int, float))
        and not isinstance(instance, bool)
        and instance < schema["minimum"]
    ):
        errors.append(f"{path}: below minimum {schema['minimum']}")

    if "minItems" in schema and isinstance(instance, list) and len(instance) < int(schema["minItems"]):
        errors.append(f"{path}: fewer than minItems {schema['minItems']}")

    if "required" in schema and isinstance(instance, dict):
        for name in schema["required"]:
            if name not in instance:
                errors.append(f"{path}: missing required property {name!r}")

    if "properties" in schema and isinstance(instance, dict):
        for name, subschema in schema["properties"].items():
            if name in instance:
                _validate(instance[name], subschema, root, f"{path}.{name}", errors)

    if schema.get("additionalProperties") is False and isinstance(instance, dict):
        known = set(schema.get("properties", {}))
        for name in instance:
            if name not in known:
                errors.append(f"{path}: unexpected property {name!r}")

    if "items" in schema and isinstance(instance, list):
        for index, item in enumerate(instance):
            _validate(item, schema["items"], root, f"{path}[{index}]", errors)


def validate(instance: Any, schema: dict[str, Any]) -> list[str]:
    """Validate a document against a schema. Returns a list of human-readable errors."""
    errors: list[str] = []
    try:
        _validate(instance, schema, schema, "$", errors)
    except ValueError as exc:
        errors.append(f"$: {exc}")
    return errors


# --------------------------------------------------------------------------------------------------
# Personal data
# --------------------------------------------------------------------------------------------------

# Heuristics, not a classifier, and deliberately conservative: they are applied to a curated fixture
# tree, where a false positive is a five-second fix and a false negative is a real problem. They do NOT
# detect names, addresses, or free-form narrative, which is the largest blind spot and is why the
# manifest also carries a declared `contains_private_data` field.
PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("long-digit-run", re.compile(r"\b\d{9,}\b")),
    ("grouped-digits", re.compile(r"\b\d{3}[-. ]\d{2}[-. ]\d{4}\b")),
    ("iban-like", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    ("phone-like", re.compile(r"\+\d[\d ().-]{7,}\d")),
    ("personal-marker", re.compile(r"(?i)\b(date of birth|d\.?o\.?b\.?|passport (no|number)|social security)\b")),
)


def scan_pii(text: str) -> list[tuple[str, str]]:
    """Return (rule, matched text) for each suspected personal-data match."""
    findings: list[tuple[str, str]] = []
    for rule, pattern in PII_PATTERNS:
        for match in pattern.finditer(text):
            findings.append((rule, match.group(0)))
    return findings


# --------------------------------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------------------------------

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("openai-style-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b")),
)

# Random-looking runs. `gitleaks` covers committed content with a much larger ruleset; this exists so the
# fixture tests can fail on their own, without docker, and so the fixture tree is checked by two
# independent implementations.
ENTROPY_CANDIDATE = re.compile(r"[A-Za-z0-9+/=_-]{32,}")
ENTROPY_THRESHOLD_BITS_PER_CHAR = 4.0


def shannon_entropy(value: str) -> float:
    """Return the Shannon entropy of a string, in bits per character."""
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for character in value:
        counts[character] = counts.get(character, 0) + 1
    length = len(value)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def scan_secrets(text: str) -> list[tuple[str, str]]:
    """Return (rule, matched text) for each suspected credential."""
    findings: list[tuple[str, str]] = []
    for rule, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            findings.append((rule, match.group(0)))
    for match in ENTROPY_CANDIDATE.finditer(text):
        candidate = match.group(0)
        if shannon_entropy(candidate) >= ENTROPY_THRESHOLD_BITS_PER_CHAR:
            findings.append(("high-entropy-string", candidate))
    return findings
