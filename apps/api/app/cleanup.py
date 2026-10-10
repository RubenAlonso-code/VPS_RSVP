"""Lifecycle cleanup entrypoint for expired uploads (package F1-03, scope decision 5).

Run inside the API container, where `DATABASE_URL` and the `OBJECT_STORAGE_*` variables are populated
by Compose:

    make storage-cleanup    # -> docker compose run --rm --no-deps -T api python -m app.cleanup

The decision about what "expired" means belongs to the use case, not to this module: the entrypoint
composes the same `build_upload_service` the API process uses and calls `cleanup_expired`, which
expires every active upload past its deadline and removes everything it put into storage. The job is
resumable by construction (bounded per pass), so F1-04 can schedule exactly this call without a new
code path — until then, an operator runs it by hand.

Like the seed, it refuses to guess: without `DATABASE_URL` the composition would be in-memory and a
run would clean nothing while reporting success.
"""

from __future__ import annotations

from app.application.uploads import DEFAULT_CLEANUP_LIMIT


def run(
    *,
    database_url: str,
    storage_endpoint: str = "",
    limit: int = DEFAULT_CLEANUP_LIMIT,
) -> int:
    """Expire overdue uploads and clean their storage. Returns how many uploads were cleaned."""
    from app.adapters.runtime import build_upload_service

    service = build_upload_service(database_url=database_url, storage_endpoint=storage_endpoint)
    return service.cleanup_expired(limit=limit)


def main() -> None:
    """Entry point for `python -m app.cleanup`. Refuses to guess a database."""
    from app.settings.config import get_settings

    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set; the cleanup refuses to guess a database.")
    cleaned = run(
        database_url=settings.database_url,
        storage_endpoint=settings.object_storage_endpoint,
    )
    print(f"storage cleanup complete: {cleaned} expired upload(s) expired and cleaned")


if __name__ == "__main__":
    main()
