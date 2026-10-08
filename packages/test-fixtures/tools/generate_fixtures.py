#!/usr/bin/env python3
"""Regenerate the byte-exact fixtures (package F0-05).

Some fixtures exist to encode a specific byte sequence: a byte order mark, invalid UTF-8, a NUL, a
right-to-left override. Those cannot be authored by typing text into an editor without risking silent
corruption, so they are produced by this script and the recipe is the script itself.

Run from the repository root or anywhere else:

    python3 packages/test-fixtures/tools/generate_fixtures.py

Run it twice and the output must be identical: the fixtures are deterministic, and the package's tests
verify the committed bytes against a fresh generation.
"""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "txt"

# Each entry is written verbatim to the named file. Comments state what the fixture is for, because a
# reviewer looking at a diff of these files cannot see a byte order mark.
FILES: dict[str, bytes] = {
    # Zero bytes. The first thing an implementation must decide is whether an empty upload is a
    # successful ingestion of nothing, which it is not.
    "empty.txt": b"",
    # Whitespace only: no token can be produced, so ingestion must refuse it rather than emit an empty
    # document that looks usable.
    "whitespace-only.txt": b"   \t  \n\t\n   \n\n  \t \n",
    # CRLF line endings. Preserved in the repository through .gitattributes; if git normalised this
    # file, the fixture would silently stop testing what it is named for.
    "crlf-newlines.txt": b"First line.\r\n\r\nSecond paragraph.\r\nThird line.\r\n",
    # UTF-8 byte order mark. A BOM is not content: it must be consumed, not turned into a token.
    "bom-utf8.txt": b"\xef\xbb\xbfThe first character of this file is a byte order mark.\n",
    # A lone continuation byte, which is not valid UTF-8. The decoder must fail with a precise location
    # rather than substitute a replacement character and carry on.
    "invalid-utf8.txt": b"Valid start.\n\xff\xfe not valid UTF-8.\nValid end.\n",
    # An embedded NUL. Text formats can carry it; downstream C libraries and naive parsers cannot.
    "nul-byte.txt": b"Before the NUL.\n\x00After the NUL.\n",
    # U+202E RIGHT-TO-LEFT OVERRIDE. Renders the following text in reverse order. Harmless in a
    # terminal, a known display-integrity problem in a review diff.
    "bidi-override.txt": "Ordinary opening. \u202eThis text renders right to left.\u202c Closing.\n".encode(),
    # Zero-width space, zero-width joiner, and a word joiner inside words, plus a zero-width no-break
    # space. They change what a user sees without changing what a tokenizer splits on.
    "zero-width.txt": "with\u200bout spaces: zero\u200dwidth here.\nword\u2060joiner and\ufefflast.\n".encode(),
    # 5000 characters without whitespace. Any naive chunker that splits on whitespace emits one token
    # and then has to decide what to do about display.
    "single-long-token.txt": (b"a" * 5000) + b"\n",
    # 2000 short tokens. Pathological token count for a file of this size, and a cheap way to catch
    # accidental quadratic behaviour.
    "many-short-tokens.txt": (" ".join(f"w{index}" for index in range(2000)) + "\n").encode(),
}


def main() -> int:
    """Write every byte-exact fixture."""
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, payload in sorted(FILES.items()):
        (FIXTURES / name).write_bytes(payload)
        print(f"wrote {name} ({len(payload)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
