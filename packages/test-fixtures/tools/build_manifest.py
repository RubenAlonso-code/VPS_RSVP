#!/usr/bin/env python3
"""Generate the fixture manifest (package F0-05).

The manifest is a build artefact. It carries a SHA-256 for every fixture, and a hand-maintained hash is
a hash that is wrong the first time somebody edits a fixture in a hurry. The metadata lives here, the
digests are computed, and the package's tests regenerate the manifest and compare it with the committed
file, so drift is caught the same way the API contract catches it.

    python3 packages/test-fixtures/tools/build_manifest.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PACKAGE_ROOT.parent.parent

CREATED = "2026-10-08"

# Authored here, in this repository, so the licence question does not arise. `generated` means the bytes
# come from a script in tools/, and `synthetic` means they were written by hand.
AUTHORED = {
    "origin": "synthetic",
    "author": "RSVP project",
    "license": "CC0-1.0",
    "created": CREATED,
    "recipe": "Hand-authored for this repository. No external source, no real data.",
    "contains_private_data": False,
}
GENERATED = {
    "origin": "generated",
    "author": "RSVP project",
    "license": "CC0-1.0",
    "created": CREATED,
    "recipe": "Generated deterministically by tools/generate_fixtures.py, which is committed and is the recipe.",
    "contains_private_data": False,
}

# (id, path, media_type, language, purpose, taxonomy, expected outcome, provenance)
FIXTURES: tuple[tuple[str, str, str, str, str, tuple[str, ...], str, dict[str, Any]], ...] = (
    (
        "txt-minimal",
        "fixtures/txt/minimal.txt",
        "text/plain",
        "en",
        "smoke",
        (),
        "accepted",
        AUTHORED,
    ),
    (
        "txt-empty",
        "fixtures/txt/empty.txt",
        "text/plain",
        "en",
        "adversarial",
        ("empty-document",),
        "rejected",
        GENERATED,
    ),
    (
        "txt-whitespace-only",
        "fixtures/txt/whitespace-only.txt",
        "text/plain",
        "en",
        "adversarial",
        ("whitespace-only",),
        "rejected",
        GENERATED,
    ),
    (
        "txt-crlf-newlines",
        "fixtures/txt/crlf-newlines.txt",
        "text/plain",
        "en",
        "parser",
        ("crlf-newlines",),
        "accepted",
        GENERATED,
    ),
    (
        "txt-bom-utf8",
        "fixtures/txt/bom-utf8.txt",
        "text/plain",
        "en",
        "adversarial",
        ("bom-prefix",),
        "accepted_after_sanitization",
        GENERATED,
    ),
    (
        "txt-invalid-utf8",
        "fixtures/txt/invalid-utf8.txt",
        "text/plain",
        "en",
        "adversarial",
        ("invalid-utf8",),
        "rejected",
        GENERATED,
    ),
    (
        "txt-nul-byte",
        "fixtures/txt/nul-byte.txt",
        "text/plain",
        "en",
        "adversarial",
        ("nul-byte",),
        "rejected",
        GENERATED,
    ),
    (
        "txt-bidi-override",
        "fixtures/txt/bidi-override.txt",
        "text/plain",
        "en",
        "adversarial",
        ("bidi-override",),
        "accepted_after_sanitization",
        GENERATED,
    ),
    (
        "txt-zero-width",
        "fixtures/txt/zero-width.txt",
        "text/plain",
        "en",
        "adversarial",
        ("zero-width-characters",),
        "accepted_after_sanitization",
        GENERATED,
    ),
    (
        "txt-single-long-token",
        "fixtures/txt/single-long-token.txt",
        "text/plain",
        "en",
        "adversarial",
        ("single-long-token",),
        "accepted",
        GENERATED,
    ),
    (
        "txt-many-short-tokens",
        "fixtures/txt/many-short-tokens.txt",
        "text/plain",
        "en",
        "adversarial",
        ("many-short-tokens",),
        "accepted",
        GENERATED,
    ),
    (
        "markdown-minimal",
        "fixtures/markdown/minimal.md",
        "text/markdown",
        "en",
        "parser",
        (),
        "accepted",
        AUTHORED,
    ),
    (
        "markdown-embedded-html-script",
        "fixtures/markdown/embedded-html-script.md",
        "text/markdown",
        "en",
        "adversarial",
        ("embedded-html-in-markdown", "active-content", "remote-fetch"),
        "accepted_after_sanitization",
        AUTHORED,
    ),
    (
        "markdown-remote-image",
        "fixtures/markdown/remote-image.md",
        "text/markdown",
        "en",
        "policy",
        ("remote-fetch",),
        "accepted_after_sanitization",
        AUTHORED,
    ),
    (
        "html-minimal",
        "fixtures/html/minimal.html",
        "text/html",
        "en",
        "parser",
        (),
        "accepted",
        AUTHORED,
    ),
    (
        "html-active-content",
        "fixtures/html/active-content.html",
        "text/html",
        "en",
        "adversarial",
        ("active-content",),
        "accepted_after_sanitization",
        AUTHORED,
    ),
    (
        "html-remote-fetch",
        "fixtures/html/remote-fetch.html",
        "text/html",
        "en",
        "adversarial",
        ("remote-fetch",),
        "accepted_after_sanitization",
        AUTHORED,
    ),
    (
        "html-entity-encoded",
        "fixtures/html/entity-encoded.html",
        "text/html",
        "en",
        "adversarial",
        ("html-entity-encoding", "active-content"),
        "accepted_after_sanitization",
        AUTHORED,
    ),
)


def build_manifest() -> dict[str, Any]:
    """Build the manifest document, computing each fixture's digest and size."""
    fixtures: list[dict[str, Any]] = []
    for fixture_id, path, media_type, language, purpose, taxonomy, outcome, provenance in FIXTURES:
        raw = (PACKAGE_ROOT / path).read_bytes()
        fixtures.append(
            {
                "id": fixture_id,
                "path": path,
                "media_type": media_type,
                "encoding": "utf-8",
                "language": language,
                "purpose": purpose,
                "taxonomy": list(taxonomy),
                "expected_policy_outcome": outcome,
                "provenance": provenance,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size_bytes": len(raw),
            }
        )
    return {
        "version": 1,
        "description": (
            "Every fixture this repository stores, with its provenance and the ingestion policy outcome "
            "it is expected to produce. Generated by tools/build_manifest.py; the tests regenerate it and "
            "fail on drift."
        ),
        "fixtures": sorted(fixtures, key=lambda entry: entry["id"]),
    }


def canonical_json(document: dict[str, Any]) -> str:
    """Serialise the manifest the way it is stored."""
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    target = PACKAGE_ROOT / "manifest.json"
    target.write_text(canonical_json(build_manifest()), encoding="utf-8")
    print(f"wrote {target.relative_to(REPO_ROOT)} ({len(FIXTURES)} fixtures)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
