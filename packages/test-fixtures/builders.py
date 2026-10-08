"""Reference builders for golden documents (package F0-05).

A golden document is the canonical content model of a fixture: nodes for structure, tokens for
playback, and a source span for every one of them so that anything derived can be traced back to the
bytes it came from.

The tokeniser here is deliberately naive. It is a fixture-building aid, not the production tokeniser:
Phase 1B owns tokenisation, and this file must not become a second, competing implementation. Its job is
to produce a correct, verifiable example of the format while no parser exists.

Offsets are Unicode code point offsets into the fixture text **after** newline normalisation, which is
stated in golden/FORMAT.md. They are not byte offsets.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_ROOT.parent.parent
FORMAT_VERSION = 1

WORD = re.compile(r"\S+")


def normalize_newlines(text: str) -> str:
    """Normalise CRLF and lone CR to LF, once, at a known point."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def paragraph_nodes(text: str) -> list[dict[str, Any]]:
    """Build one paragraph node per non-blank line, with the span of the stripped line."""
    nodes: list[dict[str, Any]] = []
    offset = 0
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped:
            start = offset + (len(line) - len(line.lstrip()))
            nodes.append(
                {
                    "id": f"node-{len(nodes) + 1}",
                    "type": "paragraph",
                    "text": stripped,
                    "source": {"start": start, "end": start + len(stripped)},
                }
            )
        offset += len(line) + 1
    return nodes


def whitespace_tokens(text: str, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split on whitespace, assigning every token to the node that contains it."""
    tokens: list[dict[str, Any]] = []
    for match in WORD.finditer(text):
        start, end = match.start(), match.end()
        owner = next(
            (node["id"] for node in nodes if node["source"]["start"] <= start < node["source"]["end"]),
            None,
        )
        if owner is None:
            # Whitespace between nodes: skip rather than invent a node the format does not have.
            continue
        tokens.append(
            {
                "index": len(tokens),
                "text": match.group(0),
                "node_id": owner,
                "source": {"start": start, "end": end},
            }
        )
    return tokens


def build_golden(
    fixture_path: str,
    *,
    document_id: str,
    title: str,
    language: str,
    media_type: str,
) -> dict[str, Any]:
    """Build a golden document for a fixture.

    `fixture_path` is relative to the package root, so the golden file names what it came from without
    embedding a machine-specific path.
    """
    raw = (PACKAGE_ROOT / fixture_path).read_bytes()
    text = normalize_newlines(raw.decode("utf-8", errors="strict"))
    nodes = paragraph_nodes(text)
    return {
        "format_version": FORMAT_VERSION,
        "source": {
            "path": fixture_path,
            "media_type": media_type,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": len(raw),
        },
        "document": {"id": document_id, "title": title, "language": language},
        "nodes": nodes,
        "tokens": whitespace_tokens(text, nodes),
    }


def canonical_json(document: dict[str, Any]) -> str:
    """Serialise a golden document the way it is stored: stable, reviewable, one trailing newline."""
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# The one golden document this package ships. Phase 1B adds more, produced by real parsers.
EXAMPLE = {
    "output": "golden/example-minimal.json",
    "fixture_path": "fixtures/txt/minimal.txt",
    "document_id": "example-minimal",
    "title": "Minimal plain-text document",
    "language": "en",
    "media_type": "text/plain",
}


def build_example() -> dict[str, Any]:
    """Build the shipped example golden document."""
    return build_golden(
        EXAMPLE["fixture_path"],
        document_id=EXAMPLE["document_id"],
        title=EXAMPLE["title"],
        language=EXAMPLE["language"],
        media_type=EXAMPLE["media_type"],
    )


def main() -> int:
    """Write the example golden document."""
    target = PACKAGE_ROOT / EXAMPLE["output"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(canonical_json(build_example()), encoding="utf-8")
    print(f"wrote {target.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
