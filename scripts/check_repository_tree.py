#!/usr/bin/env python3
"""Repository-tree check for the RSVP repository (package F0-01).

Asserts that every path required by the documented repository skeleton exists.

This is a REQUIRED-PATH check, not an exact-match check. Later packages legitimately add files and
directories; an exact-match check would fail on the first of them and stop being useful.

Usage:  python3 scripts/check_repository_tree.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DIRECTORIES = (
    ".github",
    ".github/workflows",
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
    "apps/api/app/api",
    "apps/api/app/contract",
    "packages/contracts/generated",
    "packages/contracts/fixtures",
    "packages/contracts/tests",
    "packages/test-fixtures/fixtures",
    "packages/test-fixtures/fixtures/txt",
    "packages/test-fixtures/fixtures/markdown",
    "packages/test-fixtures/fixtures/html",
    "packages/test-fixtures/golden",
    "packages/test-fixtures/schema",
    "packages/test-fixtures/tests",
    "packages/test-fixtures/tools",
    "scripts",
)

REQUIRED_FILES = (
    ".gitignore",
    ".dockerignore",
    ".gitattributes",
    ".gitleaks.toml",
    ".pre-commit-config.yaml",
    ".github/workflows/ci.yml",
    "ruff.toml",
    "mypy.ini",
    "README.md",
    "CONTRIBUTING.md",
    "CODEOWNERS",
    "compose.yaml",
    "Makefile",
    "env.example",
    "docs/architecture/README.md",
    "docs/architecture/PLAN_RSVP.md",
    "docs/architecture/dependency-rules.md",
    "docs/architecture/api-contract.md",
    "docs/decisions/0001-modular-monolith.md",
    "docs/decisions/0002-celery-for-async-work.md",
    "docs/decisions/0003-canonical-content-model.md",
    "docs/decisions/0004-local-rsvp-playback.md",
    "docs/decisions/0005-reverse-proxy-entrypoint.md",
    "docs/decisions/0006-object-storage-provider.md",
    "docs/decisions/0007-contract-first-api-workflow.md",
    "docs/decisions/0008-quality-gates.md",
    "docs/decisions/0009-fixture-policy.md",
    "docs/development/verification.md",
    "docs/development/tooling.md",
    "docs/development/golden-review.md",
    "infra/compose/local.yaml",
    "infra/proxy/Caddyfile",
    "infra/storage/Dockerfile",
    "infra/storage/garage.toml",
    "infra/storage/garage-init.sh",
    "apps/api/Dockerfile",
    "apps/api/requirements.txt",
    "apps/api/requirements-dev.txt",
    "apps/api/app/main.py",
    "apps/api/app/worker.py",
    "apps/api/app/api/errors.py",
    "apps/api/app/api/health.py",
    "apps/api/app/api/middleware.py",
    "apps/api/app/api/openapi.py",
    "apps/api/app/api/schemas.py",
    "apps/api/app/contract/export.py",
    "apps/api/tests/test_error_envelope.py",
    "apps/web/Dockerfile",
    "apps/web/eslint.config.mjs",
    "apps/web/lib/api-client.ts",
    "apps/web/package.json",
    "apps/web/package-lock.json",
    "packages/contracts/README.md",
    "packages/contracts/openapi.json",
    "packages/contracts/package.json",
    "packages/contracts/generated/api.d.ts",
    "packages/contracts/fixtures/base.json",
    "packages/contracts/fixtures/breaking.json",
    "packages/contracts/fixtures/compatible.json",
    "packages/contracts/tests/test_compatibility.py",
    "packages/test-fixtures/README.md",
    "packages/test-fixtures/manifest.json",
    "packages/test-fixtures/taxonomy.json",
    "packages/test-fixtures/builders.py",
    "packages/test-fixtures/validators.py",
    "packages/test-fixtures/schema/manifest.schema.json",
    "packages/test-fixtures/schema/taxonomy.schema.json",
    "packages/test-fixtures/golden/FORMAT.md",
    "packages/test-fixtures/golden/example-minimal.json",
    "packages/test-fixtures/tools/generate_fixtures.py",
    "packages/test-fixtures/tools/build_manifest.py",
    "packages/test-fixtures/tests/test_fixtures.py",
    "scripts/bootstrap.sh",
    "scripts/healthcheck.sh",
    "scripts/check-contracts.sh",
    "scripts/check_openapi_compatibility.py",
    "scripts/check_repository_tree.py",
    "scripts/check_dependency_boundaries.py",
    "scripts/check_doc_links.py",
)

# Scripts invoked directly by the Makefile. Without the executable bit they fail with a bare
# "Permission denied", and a check that silently never runs is worse than no check at all.
REQUIRED_EXECUTABLE = (
    "scripts/bootstrap.sh",
    "scripts/healthcheck.sh",
    "scripts/check-contracts.sh",
)


def main() -> int:
    missing_dirs = sorted(p for p in REQUIRED_DIRECTORIES if not (REPO_ROOT / p).is_dir())
    missing_files = sorted(p for p in REQUIRED_FILES if not (REPO_ROOT / p).is_file())
    not_executable = sorted(
        p for p in REQUIRED_EXECUTABLE if not (REPO_ROOT / p).is_file() or not os.access(REPO_ROOT / p, os.X_OK)
    )

    print(f"repository-tree check — root: {REPO_ROOT}")
    print(f"  required directories: {len(REQUIRED_DIRECTORIES)}")
    print(f"  required files:       {len(REQUIRED_FILES)}")
    print(f"  required executable:  {len(REQUIRED_EXECUTABLE)}")

    if not missing_dirs and not missing_files and not not_executable:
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

    if not_executable:
        print(f"FAIL: {len(not_executable)} script(s) missing the executable bit:")
        for path in not_executable:
            print(f"  - {path}")
        print("  Fix with: chmod +x <path>")

    print("See docs/architecture/README.md, section 'Repository Structure'.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
