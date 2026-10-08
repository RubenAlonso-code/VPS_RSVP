#!/usr/bin/env python3
"""Repository-tree check for the RSVP repository (package F0-01).

Asserts that every path required by the documented repository skeleton exists.

This is a REQUIRED-PATH check, not an exact-match check. Later packages legitimately add files and
directories; an exact-match check would fail on the first of them and stop being useful.

Usage:  python3 scripts/check_repository_tree.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DIRECTORIES = (
    "apps",
    "apps/web",
    "apps/web/app",
    "apps/web/components",
    "apps/web/features",
    "apps/web/lib",
    "apps/web/workers",
    "apps/web/public",
    "apps/api",
    "apps/api/app",
    "apps/api/app/domain",
    "apps/api/app/application",
    "apps/api/app/adapters",
    "apps/api/app/api",
    "apps/api/app/workers",
    "apps/api/app/settings",
    "apps/api/migrations",
    "apps/api/tests",
    "packages",
    "packages/contracts",
    "packages/rsvp-engine",
    "packages/design-system",
    "packages/test-fixtures",
    "services",
    "infra",
    "infra/compose",
    "infra/proxy",
    "infra/kubernetes",
    "infra/observability",
    "docs",
    "docs/architecture",
    "docs/operations",
    "docs/privacy",
    "docs/decisions",
    "docs/development",
    "scripts",
)

REQUIRED_FILES = (
    ".gitignore",
    "README.md",
    "CONTRIBUTING.md",
    "CODEOWNERS",
    "compose.yaml",
    "Makefile",
    "env.example",
    "docs/architecture/README.md",
    "docs/architecture/PLAN_RSVP.md",
    "docs/architecture/dependency-rules.md",
    "docs/decisions/0001-modular-monolith.md",
    "docs/decisions/0002-celery-for-async-work.md",
    "docs/decisions/0003-canonical-content-model.md",
    "docs/decisions/0004-local-rsvp-playback.md",
    "docs/decisions/0005-reverse-proxy-entrypoint.md",
    "docs/decisions/0006-object-storage-provider.md",
    "docs/development/verification.md",
    "infra/compose/local.yaml",
    "infra/proxy/Caddyfile",
    "infra/storage/Dockerfile",
    "infra/storage/garage.toml",
    "infra/storage/garage-init.sh",
    "apps/api/Dockerfile",
    "apps/api/requirements.txt",
    "apps/api/app/main.py",
    "apps/api/app/worker.py",
    "apps/web/Dockerfile",
    "apps/web/package.json",
    "apps/web/package-lock.json",
    "scripts/bootstrap.sh",
    "scripts/healthcheck.sh",
    "scripts/check_repository_tree.py",
    "scripts/check_dependency_boundaries.py",
    "scripts/check_doc_links.py",
)


def main() -> int:
    missing_dirs = sorted(p for p in REQUIRED_DIRECTORIES if not (REPO_ROOT / p).is_dir())
    missing_files = sorted(p for p in REQUIRED_FILES if not (REPO_ROOT / p).is_file())

    print(f"repository-tree check — root: {REPO_ROOT}")
    print(f"  required directories: {len(REQUIRED_DIRECTORIES)}")
    print(f"  required files:       {len(REQUIRED_FILES)}")

    if not missing_dirs and not missing_files:
        print("OK: every required path exists.")
        return 0

    if missing_dirs:
        label = "directory" if len(missing_dirs) == 1 else "directories"
        print(f"FAIL: {len(missing_dirs)} required {label} missing:")
        for path in missing_dirs:
            print(f"  - {path}")

    if missing_files:
        print(f"FAIL: {len(missing_files)} required file(s) missing:")
        for path in missing_files:
            print(f"  - {path}")

    print("See docs/architecture/README.md, section 'Repository Structure'.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
