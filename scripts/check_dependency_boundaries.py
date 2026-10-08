#!/usr/bin/env python3
"""Dependency-boundary check for the RSVP repository (package F0-01).

Fails when domain code imports framework, ORM, queue, or provider-SDK modules.

Rule source: docs/architecture/PLAN_RSVP.md:166 and docs/architecture/README.md:165.
The forbidden lists below are mirrored in docs/architecture/dependency-rules.md. Keep them in sync.

Usage:  python3 scripts/check_dependency_boundaries.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

PYTHON_FORBIDDEN = (
    "fastapi",
    "starlette",
    "uvicorn",
    "flask",
    "django",
    "sqlalchemy",
    "alembic",
    "asyncpg",
    "psycopg",
    "psycopg2",
    "celery",
    "kombu",
    "redis",
    "boto3",
    "botocore",
    "minio",
    "openai",
    "anthropic",
    "google.generativeai",
    "httpx",
    "aiohttp",
    "requests",
    "transformers",
    "spacy",
    "torch",
)

JS_FORBIDDEN = (
    "react",
    "react-dom",
    "next",
    "express",
    "fastify",
    "axios",
    "@prisma/client",
    "socket.io",
)

TARGETS = (
    ("apps/api/app/domain", (".py",), "python"),
    ("packages/rsvp-engine", (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"), "javascript"),
)

JS_IMPORT_RE = re.compile(
    r"""(?:from\s*|require\s*\(\s*|import\s*\(\s*|^\s*import\s*)['"]([^'"]+)['"]""",
    re.MULTILINE,
)


def matches(module: str, forbidden: tuple[str, ...]) -> str | None:
    """Return the forbidden entry matched by a dotted or slashed module name, if any."""
    for entry in forbidden:
        if module == entry or module.startswith(entry + ".") or module.startswith(entry + "/"):
            return entry
    return None


def python_findings(path: Path) -> tuple[list[tuple[int, str, str]], str | None]:
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [], f"cannot parse ({exc.msg} at line {exc.lineno})"

    findings: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                hit = matches(alias.name, PYTHON_FORBIDDEN)
                if hit:
                    findings.append((node.lineno, alias.name, hit))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module:
                hit = matches(module, PYTHON_FORBIDDEN)
                if hit:
                    findings.append((node.lineno, module, hit))
    return findings, None


def strip_js_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    source = re.sub(r"(?m)^\s*//.*$", "", source)
    source = re.sub(r"(?<!:)//[^\n]*$", "", source, flags=re.MULTILINE)
    return source


def javascript_findings(path: Path) -> tuple[list[tuple[int, str, str]], str | None]:
    source = strip_js_comments(path.read_text(encoding="utf-8", errors="replace"))
    findings: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(source.splitlines(), start=1):
        for specifier in JS_IMPORT_RE.findall(line):
            hit = matches(specifier, JS_FORBIDDEN)
            if hit:
                findings.append((lineno, specifier, hit))
    return findings, None


def main() -> int:
    print(f"dependency-boundary check — root: {REPO_ROOT}")
    print(f"  python forbidden modules: {len(PYTHON_FORBIDDEN)}")
    print(f"  js/ts forbidden modules:  {len(JS_FORBIDDEN)}")

    total_sources = 0
    findings: list[tuple[Path, int, str, str]] = []
    parse_warnings: list[tuple[Path, str]] = []

    for relative, suffixes, language in TARGETS:
        directory = REPO_ROOT / relative
        if not directory.is_dir():
            print(f"  note: {relative} does not exist yet — not applicable")
            continue

        sources = sorted(p for p in directory.rglob("*") if p.is_file() and p.suffix in suffixes)
        if not sources:
            joined = ", ".join(suffixes)
            print(f"  note: {relative} contains no sources ({joined}) yet — nothing to scan")
            continue

        total_sources += len(sources)
        finder = python_findings if language == "python" else javascript_findings
        for path in sources:
            file_findings, warning = finder(path)
            if warning:
                parse_warnings.append((path.relative_to(REPO_ROOT), warning))
            for lineno, module, entry in file_findings:
                findings.append((path.relative_to(REPO_ROOT), lineno, module, entry))

    print(f"  sources scanned: {total_sources}")

    for path, warning in parse_warnings:
        print(f"  WARN: {path}: {warning}")

    if not findings:
        print("OK: no forbidden imports in domain code.")
        return 0

    print(f"FAIL: {len(findings)} forbidden import(s):")
    for path, lineno, module, entry in findings:
        print(f"  - {path}:{lineno}: imports '{module}' (forbidden: {entry})")
    print("See docs/architecture/dependency-rules.md.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
