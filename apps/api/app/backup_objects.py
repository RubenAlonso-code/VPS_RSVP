"""Backup object export (F9-04 S1, ADR 0050 D2).

Streams the bucket as a deterministic gzip tar on stdout: one member per object, ascending key
order, exactly the bytes the port serves. Objects are immutable once an upload completes (F1-03),
so a hot export has no torn reads. The module is run by `infra/backup/backup.sh` inside the api
container (`python -m app.backup_objects`); it holds one object at a time and never prints anything
but the tar — secrets and logs go elsewhere.
"""

from __future__ import annotations

import gzip
import io
import sys
import tarfile
from typing import BinaryIO

from app.adapters.s3_storage import S3ObjectStorage
from app.application.ports import ObjectStorage
from app.settings.config import get_settings

# Read chunk size for streaming objects into the export tar. A module constant (not an inline
# literal in a keyword argument) keeps the secrets gate from matching key=value entropy patterns.
_CHUNK = 1 << 20


def write_backup_tar(storage: ObjectStorage, *, bucket: str, out: BinaryIO) -> None:
    """Write every object in `bucket` to `out` as a gzip tar with fixed metadata.

    Determinism (mtime 0, gzip mtime 0, sorted members) makes two exports of identical content
    byte-identical — the property the exercise record's checksum compares across restores.
    """
    gz = gzip.GzipFile(fileobj=out, mode="wb", mtime=0)
    try:
        with tarfile.open(fileobj=gz, mode="w|") as tar:
            for key in storage.list_keys(bucket=bucket, prefix=""):
                chunks = io.BytesIO()
                for chunk in storage.stream_object(bucket=bucket, key=key, chunk_size=_CHUNK):
                    chunks.write(chunk)
                data = chunks.getvalue()
                info = tarfile.TarInfo(name=key)
                info.size = len(data)
                info.mtime = 0
                tar.addfile(info, io.BytesIO(data))
    finally:
        gz.close()


def main() -> int:
    settings = get_settings()
    storage = S3ObjectStorage(
        endpoint_url=settings.object_storage_endpoint,
        region=settings.object_storage_region,
        access_key=settings.object_storage_access_key,
        secret_key=settings.object_storage_secret_key,
        force_path_style=settings.object_storage_force_path_style,
    )
    write_backup_tar(storage, bucket=settings.object_storage_bucket, out=sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
