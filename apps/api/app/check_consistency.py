"""Consistency check entrypoint (F9-04 S4, ADR 0050 D5): `python -m app.check_consistency`.

Runs inside the api container (via `make check-consistency`) against the stack's real database and
object storage. The database is the source of expected references (`object_references.key` with
recorded digests, plus `exports.object_key` where a digest was recorded; exports without one are
presence-only). Storage is streamed — one object at a time — to compute actual digests. The pure
classifier (app.domain.consistency) decides; this module only gathers evidence and reports.

Exit code 0 with a clean report, 1 with any defect: the release checklist's backup checkpoint and
the pilot runbooks rely on that contract.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import Engine, create_engine, text

from app.adapters.s3_storage import S3ObjectStorage
from app.domain.consistency import ConsistencyReport, classify_references
from app.settings.config import get_settings

# The engine here is a read-only reporting tool: no session, no transaction discipline, one query.
_EXPECTED_SQL = text(
    "SELECT key, sha256_hex FROM object_references "
    "UNION ALL "
    "SELECT object_key, sha256_hex FROM exports WHERE object_key IS NOT NULL"
)

_CHUNK = 1 << 20


def _expected(engine: Engine) -> dict[str, str | None]:
    with engine.connect() as connection:
        rows = connection.execute(_EXPECTED_SQL)
        expected: dict[str, str | None] = {}
        for key, digest in rows:
            # A key referenced twice (upload + export) keeps the first recorded digest; equality is
            # what the mismatch check needs, and both rows hash the same bytes.
            expected.setdefault(key, digest)
        return expected


def _present(storage: S3ObjectStorage, bucket: str) -> dict[str, str]:
    present: dict[str, str] = {}
    for key in storage.list_keys(bucket=bucket, prefix=""):
        digest = hashlib.sha256()
        for chunk in storage.stream_object(bucket=bucket, key=key, chunk_size=_CHUNK):
            digest.update(chunk)
        present[key] = digest.hexdigest()
    return present


def _print_report(report: ConsistencyReport) -> None:
    print(f"consistency: {report.defect_count} defect(s)")
    for label, keys in (("missing", report.missing), ("orphan", report.orphans), ("mismatch", report.mismatches)):
        for key in keys:
            print(f"  {label}: {key}")


def main() -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    storage = S3ObjectStorage(
        endpoint_url=settings.object_storage_endpoint,
        region=settings.object_storage_region,
        access_key=settings.object_storage_access_key,
        secret_key=settings.object_storage_secret_key,
        force_path_style=settings.object_storage_force_path_style,
    )
    report = classify_references(expected=_expected(engine), present=_present(storage, settings.object_storage_bucket))
    _print_report(report)
    return 0 if report.defect_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
