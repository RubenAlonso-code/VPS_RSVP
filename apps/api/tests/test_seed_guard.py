"""The synthetic seed must refuse to run against a production deployment.

Its users share a password published in this repository, so they must never exist on a deployed
instance.
"""

from __future__ import annotations

from types import SimpleNamespace

import app.seed as seed_module
import app.settings.config as config
import pytest


def test_seed_refuses_production(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(app_env="production", database_url="postgresql+psycopg://x@y/z")
    monkeypatch.setattr(config, "get_settings", lambda: fake)
    called = False

    def _seed(**_: object) -> dict[str, int]:
        nonlocal called
        called = True
        return {"tenants": 0, "skipped": 0}

    monkeypatch.setattr(seed_module, "seed", _seed)
    with pytest.raises(SystemExit, match="production"):
        seed_module.main()
    assert not called
