"""Structural tests for the production compose overlay (F9-03, ADR 0049).

These tests resolve the production configuration (`docker compose config` over
compose.yaml + the host overlay + infra/compose/prod.yaml) and pin the release contract: the
migration one-shot gates the application services, the app-facing services are hardened, and
production configuration fails closed. They never start containers; the whole module skips when
the Docker CLI or the `.env` required by interpolation is unavailable (the hermetic gate expects
neither).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from unittest import TestCase, skipUnless

_REPO_ROOT = Path(__file__).resolve().parents[3]

_FILES = [
    "-f",
    "compose.yaml",
    "-f",
    "infra/compose/local.yaml",
    "-f",
    "infra/compose/prod.yaml",
]

@lru_cache(maxsize=1)
def _production_services() -> dict[str, dict] | None:
    """Resolved service map of the production overlay.

    Returns None only when the module cannot meaningfully run here (no Docker CLI, no `.env`). A
    config that EXISTS but does not resolve is a defect of the overlay, not of the environment: it
    raises, so a broken production baseline is a loud failure rather than a silent skip.
    """
    if shutil.which("docker") is None or not (_REPO_ROOT / ".env").exists():
        return None
    proc = subprocess.run(
        ["docker", "compose", *_FILES, "config", "--format", "json"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "the production compose overlay does not resolve: " + proc.stderr.strip()
        )
    return json.loads(proc.stdout)["services"]

_configured = _production_services  # resolved config present == module can run

@skipUnless(_configured(), "a resolvable production compose config (Docker CLI + .env) is required")
class ProductionComposeOverlay(TestCase):
    """The production release contract, pinned structurally (F9-03 S2/S3/S4)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.services = _production_services() or {}

    def test_migrate_is_a_one_shot_release_job(self) -> None:
        migrate = self.services["migrate"]
        self.assertEqual(migrate["command"], ["alembic", "upgrade", "head"])
        self.assertEqual(migrate["restart"], "no")
        # Same image the api runs: one dependency tree, no drift (ADR 0049 D3). compose config
        # resolves build contexts to absolute paths, so compare identity, not the literal string.
        self.assertEqual(
            migrate["build"]["context"], self.services["api"]["build"]["context"]
        )

    def test_migrate_runs_the_reviewed_migrations_read_only(self) -> None:
        ro_mounts = [v for v in self.services["migrate"]["volumes"] if v.get("read_only")]
        targets = {v["target"] for v in ro_mounts}
        self.assertIn("/app/alembic.ini", targets)
        self.assertIn("/app/migrations", targets)

    def test_migrate_gates_api_and_worker(self) -> None:
        for service in ("api", "worker"):
            condition = self.services[service]["depends_on"]["migrate"]["condition"]
            self.assertEqual(
                condition,
                "service_completed_successfully",
                f"{service} must start only after the release migration completed",
            )

    def test_app_facing_services_are_hardened(self) -> None:
        for name in ("api", "worker", "web", "proxy"):
            service = self.services[name]
            self.assertIn("ALL", service["cap_drop"], name)
            self.assertIn("no-new-privileges", service["security_opt"], name)
            self.assertTrue(service["read_only"], name)
            self.assertIn("/tmp", service["tmpfs"], name)

    def test_proxy_gets_only_the_capability_it_needs(self) -> None:
        # The caddy image ships cap_net_bind_service as a file capability; without NET_BIND_SERVICE
        # in the bounding set exec fails (F9-03 rehearsal). It must be the ONLY capability added.
        self.assertEqual(self.services["proxy"]["cap_add"], ["NET_BIND_SERVICE"])
        for name in ("api", "worker", "web"):
            self.assertNotIn("cap_add", self.services[name], name)

    def test_data_services_keep_entrypoint_capabilities(self) -> None:
        # Their entrypoints need default capabilities (postgres initialises its data dir at first
        # boot); they still must not escalate privileges (ADR 0049 D2).
        for name in ("postgres", "redis", "garage"):
            service = self.services[name]
            self.assertIn("no-new-privileges", service["security_opt"], name)
            self.assertIsNot(service.get("read_only"), True, name)

    def test_production_environment_fails_closed(self) -> None:
        env = self.services["api"]["environment"]
        self.assertEqual(env["APP_ENV"], "production")
        self.assertEqual(env["SESSION_COOKIE_SECURE"], "true")
