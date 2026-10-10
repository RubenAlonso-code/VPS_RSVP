"""The cleanup entrypoint (`app.cleanup`): composition, refusal to guess, and resumability.

The expiry semantics are proven against the use case in `test_upload_service.py`; here the entrypoint
itself is what is under test: it composes the runtime's durable service, it refuses to run without a
database rather than cleaning nothing while reporting success, and it forwards the limit unchanged.
"""

from __future__ import annotations

import pytest
from app import cleanup


def test_main_refuses_to_guess_a_database(monkeypatch) -> None:
    """Without DATABASE_URL the composition would be in-memory: a successful-looking no-op."""
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        cleanup.main()


def test_run_forwards_its_limit_to_the_service(monkeypatch) -> None:
    """The entrypoint is a composition, not a policy: the limit reaches the use case unchanged."""
    seen: dict[str, int] = {}

    class StubService:
        def cleanup_expired(self, *, limit: int, request_id: str | None = None) -> int:
            seen["limit"] = limit
            return 3

    def fake_builder(**kwargs):
        return StubService()

    monkeypatch.setattr("app.adapters.runtime.build_upload_service", fake_builder)
    assert cleanup.run(database_url="postgresql://stub", storage_endpoint="", limit=7) == 3
    assert seen == {"limit": 7}
