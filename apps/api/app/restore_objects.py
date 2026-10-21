"""Backup object restore (F9-04 S3, ADR 0050 D4): `python -m app.restore_objects`.

Reads the export tar produced by `app.backup_objects` on stdin and writes each member back through
the ObjectStorage port — never boto3 directly (only the S3 adapter knows boto3 exists). Writes go
through the multipart verbs because that is the port's only write path; for complete objects one
part is the whole object. The drill targets a throwaway bucket or prefix (ADR 0050 D4); the real
bucket is for an actual disaster only.
"""

from __future__ import annotations

import os
import sys
import tarfile
from typing import BinaryIO

from app.adapters.s3_storage import S3ObjectStorage
from app.application.ports import ObjectStorage
from app.domain.uploads import CommittedPart
from app.settings.config import get_settings


def read_restore_tar(storage: ObjectStorage, *, bucket: str, tar_file: BinaryIO, prefix: str = "") -> int:
    """Restore every tar member into `bucket` under `prefix`, returning how many were restored."""
    restored = 0
    with tarfile.open(fileobj=tar_file, mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            extracted = tar.extractfile(member)
            if extracted is None:  # pragma: no cover - isfile() members always extract
                continue
            key = prefix + member.name
            data = extracted.read()
            upload_id = storage.create_multipart_upload(bucket=bucket, key=key, content_type="application/octet-stream")
            etag = storage.upload_part(bucket=bucket, key=key, part_number=1, storage_upload_id=upload_id, data=data)
            storage.complete_multipart_upload(
                bucket=bucket,
                key=key,
                storage_upload_id=upload_id,
                parts=[CommittedPart(part_number=1, etag=etag)],
            )
            restored += 1
    return restored


def main() -> int:
    settings = get_settings()
    storage = S3ObjectStorage(
        endpoint_url=settings.object_storage_endpoint,
        region=settings.object_storage_region,
        access_key=settings.object_storage_access_key,
        secret_key=settings.object_storage_secret_key,
        force_path_style=settings.object_storage_force_path_style,
    )
    # RESTORE_PREFIX is the drill's isolation: a throwaway prefix of the same bucket (the app key
    # already has rights there) keeps a rehearsal from touching the live key space. Empty prefix
    # means an actual disaster restore into the real keys.
    prefix = os.environ.get("RESTORE_PREFIX", "")
    count = read_restore_tar(storage, bucket=settings.object_storage_bucket, tar_file=sys.stdin.buffer, prefix=prefix)
    print(f"restored {count} object(s) into {settings.object_storage_bucket} prefix '{prefix}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
