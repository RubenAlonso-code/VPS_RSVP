#!/usr/bin/env python3
"""Documentation link check for the RSVP repository (package F0-01).

Fails when a relative Markdown link does not resolve to an existing path, or when a link escapes the
repository root.

Ignores absolute URLs, mailto links, and pure anchors. Reference-style links and auto-links are not
checked.

Usage:  python3 scripts/check_doc_links.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ROOT_DOCUMENTS = ("README.md", "CONTRIBUTING.md")
DOCS_DIRECTORY = "docs"

LINK_RE = re.compile(r"\[[^\]]*\]\(\s*([^)\s]+?)(?:\s+\"[^\"]*\")?\s*\)")
IGNORED_PREFIXES = ("http://", "https://", "mailto:", "#")


def markdown_files() -> list[Path]:
    files = [REPO_ROOT / name for name in ROOT_DOCUMENTS if (REPO_ROOT / name).is_file()]
    docs = REPO_ROOT / DOCS_DIRECTORY
    if docs.is_dir():
        files.extend(p for p in docs.rglob("*.md") if p.is_file())
    return sorted(set(files))


def main() -> int:
    files = markdown_files()
    print(f"documentation link check — root: {REPO_ROOT}")
    print(f"  markdown files scanned: {len(files)}")

    checked = 0
    broken: list[tuple[Path, int, str]] = []
    escaped: list[tuple[Path, int, str]] = []

    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for raw_target in LINK_RE.findall(line):
                target = raw_target.strip()
                if not target or target.startswith(IGNORED_PREFIXES):
                    continue
                target = target.split("#", 1)[0]
                if not target:
                    continue

                checked += 1
                resolved = (path.parent / target).resolve()
                try:
                    resolved.relative_to(REPO_ROOT)
                except ValueError:
                    escaped.append((path.relative_to(REPO_ROOT), lineno, target))
                    continue
                if not resolved.exists():
                    broken.append((path.relative_to(REPO_ROOT), lineno, target))

    print(f"  relative links checked: {checked}")

    if not broken and not escaped:
        print("OK: every relative link resolves.")
        return 0

    if escaped:
        print(f"FAIL: {len(escaped)} link(s) escape the repository root:")
        for path, lineno, target in escaped:
            print(f"  - {path}:{lineno}: {target}")

    if broken:
        print(f"FAIL: {len(broken)} broken relative link(s):")
        for path, lineno, target in broken:
            print(f"  - {path}:{lineno}: {target}")

    return 1


if __name__ == "__main__":
    sys.exit(main())
