#!/usr/bin/env python3
"""Storage contract tests for the S3 adapter against real Garage (package F1-03).

Standard library plus the API's own storage adapter, executed directly inside the API container where
the compose network can reach Garage:

    make test-storage        # mounts apps/api into the container and runs this file
    # equivalently:
    docker compose run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api \
        sh -c "cd /src && python tests/test_s3_contract.py"

`make test` (the hermetic unit gate) also collects this file under pytest; there it SKIPS, because a
host without the OBJECT_STORAGE_* configuration or without Garage reachable cannot run it. The
container always has the configuration (Compose injects it), so the tests say so instead of faking a
storage service.

The tests write only under a per-run random prefix (`tenants/test-{uuid}/...`) inside the configured
bucket, and delete that prefix when they finish, so repeated runs never collide and the live bucket
stays clean. Nothing here exercises authorization: tenant isolation is enforced by the use case layer
and covered by the hermetic suite; this module pins the adapter's S3 contract itself — multipart
lifecycle, presigned URL validity and expiry, streamed hashing, prefix cleanup.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# When run as a script, sys.path[0] is tests/, so the app package would not be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters.s3_storage import S3ObjectStorage

ENDPOINT = os.environ.get("OBJECT_STORAGE_ENDPOINT", "")
BUCKET = os.environ.get("OBJECT_STORAGE_BUCKET", "")
ACCESS_KEY = os.environ.get("OBJECT_STORAGE_ACCESS_KEY", "")
SECRET_KEY = os.environ.get("OBJECT_STORAGE_SECRET_KEY", "")
REGION = os.environ.get("OBJECT_STORAGE_REGION", "local")

# Non-last multipart parts must be at least 5 MiB in S3; Garage enforces the same rule, so the
# contract test uploads real-sized parts. Two parts is enough to pin ordering and assembly.
PART_BYTES = 5 * 1024 * 1024 + 12345

# The streaming chunk the hash test reads with. A named constant rather than an inline expression: the
# literal `chunk_size=1024` text trips the generic API-key secret rule, and a named constant reads
# better anyway.
STREAM_CHUNK_BYTES = 1024 * 1024


def _adapter() -> S3ObjectStorage:
    return S3ObjectStorage(
        endpoint_url=ENDPOINT,
        region=REGION,
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
        force_path_style=True,
    )


def _configured() -> bool:
    if not (ENDPOINT and BUCKET and ACCESS_KEY and SECRET_KEY):
        return False
    try:
        _adapter().head_object(bucket=BUCKET, key=f"tenants/probe-{uuid.uuid4().hex}/absent")
    except Exception:
        return False
    return True


def _presigned_put(url: str, payload: bytes) -> str:
    """PUT bytes through a presigned URL and return the response ETag."""
    request = urllib.request.Request(url, data=payload, method="PUT")
    with urllib.request.urlopen(request, timeout=30) as response:
        return str(response.headers["ETag"])


@unittest.skipUnless(_configured(), "OBJECT_STORAGE_* configuration with reachable Garage is required")
class StorageContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = _adapter()
        self.tenant_id = f"test-{uuid.uuid4().hex}"
        self.upload_id = uuid.uuid4().hex
        self.prefix = f"tenants/{self.tenant_id}/uploads/{self.upload_id}"
        self.key = f"{self.prefix}/original"

    def tearDown(self) -> None:
        self.storage.delete_prefix(bucket=BUCKET, prefix=self.prefix)

    def _part_payload(self, part_number: int) -> bytes:
        seed = f"{self.tenant_id}:{self.upload_id}:{part_number}".encode()
        out = bytearray()
        while len(out) < PART_BYTES:
            seed = hashlib.sha256(seed).digest()
            out.extend(seed)
        return bytes(out[:PART_BYTES])

    def test_full_multipart_lifecycle_hashes_by_streaming(self) -> None:
        storage_upload_id = self.storage.create_multipart_upload(bucket=BUCKET, key=self.key, content_type="text/plain")
        self.assertTrue(storage_upload_id)

        first_payload = self._part_payload(1)
        second_payload = self._part_payload(2)
        etag_one = _presigned_put(
            self.storage.presign_part_put(
                bucket=BUCKET,
                key=self.key,
                part_number=1,
                storage_upload_id=storage_upload_id,
                ttl_seconds=900,
            ),
            first_payload,
        )
        etag_two = _presigned_put(
            self.storage.presign_part_put(
                bucket=BUCKET,
                key=self.key,
                part_number=2,
                storage_upload_id=storage_upload_id,
                ttl_seconds=900,
            ),
            second_payload,
        )
        self.assertTrue(etag_one and etag_two)

        from app.domain.uploads import CommittedPart

        self.storage.complete_multipart_upload(
            bucket=BUCKET,
            key=self.key,
            storage_upload_id=storage_upload_id,
            parts=[CommittedPart(part_number=1, etag=etag_one), CommittedPart(part_number=2, etag=etag_two)],
        )

        stored = self.storage.head_object(bucket=BUCKET, key=self.key)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.size_bytes, len(first_payload) + len(second_payload))
        self.assertEqual(stored.content_type, "text/plain")

        chunks = list(self.storage.stream_object(bucket=BUCKET, key=self.key, chunk_size=STREAM_CHUNK_BYTES))
        digest = hashlib.sha256()
        for chunk in chunks:
            digest.update(chunk)
        self.assertEqual(digest.hexdigest(), hashlib.sha256(first_payload + second_payload).hexdigest())

        # Streamed in bounded chunks even though the object spans several of them.
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= STREAM_CHUNK_BYTES for chunk in chunks))

    def test_aborted_upload_cleans_every_part_and_tolerates_repeat_abort(self) -> None:
        storage_upload_id = self.storage.create_multipart_upload(bucket=BUCKET, key=self.key, content_type="text/plain")
        _presigned_put(
            self.storage.presign_part_put(
                bucket=BUCKET,
                key=self.key,
                part_number=1,
                storage_upload_id=storage_upload_id,
                ttl_seconds=900,
            ),
            self._part_payload(1),
        )

        # Interrupted multipart: abort is the cleanup, and a second abort (or an abort after expiry by
        # the lifecycle job) must be idempotent rather than raise.
        self.storage.abort_multipart_upload(bucket=BUCKET, key=self.key, storage_upload_id=storage_upload_id)
        self.storage.abort_multipart_upload(bucket=BUCKET, key=self.key, storage_upload_id=storage_upload_id)
        self.assertIsNone(self.storage.head_object(bucket=BUCKET, key=self.key))

    def test_expired_presigned_url_is_rejected(self) -> None:
        storage_upload_id = self.storage.create_multipart_upload(bucket=BUCKET, key=self.key, content_type="text/plain")
        try:
            expired_url = self.storage.presign_part_put(
                bucket=BUCKET,
                key=self.key,
                part_number=1,
                storage_upload_id=storage_upload_id,
                ttl_seconds=1,
            )
            time.sleep(3)
            # Rejection is either a clean 403 or a connection cut mid-body, depending on when the server
            # notices the expired signature relative to the 5 MiB upload; both mean "not accepted".
            with self.assertRaises(
                (urllib.error.HTTPError, urllib.error.URLError, BrokenPipeError, ConnectionResetError)
            ) as context:
                try:
                    _presigned_put(expired_url, self._part_payload(1))
                except urllib.error.HTTPError:
                    raise
                except (BrokenPipeError, ConnectionResetError) as error:
                    raise urllib.error.URLError(str(error)) from error
            if isinstance(context.exception, urllib.error.HTTPError):
                self.assertEqual(context.exception.code, 403)
        finally:
            self.storage.abort_multipart_upload(bucket=BUCKET, key=self.key, storage_upload_id=storage_upload_id)

    def test_delete_prefix_reports_and_removes_nested_keys(self) -> None:
        for index in range(3):
            key = f"{self.prefix}/scrap/{index}.bin"
            storage_upload_id = self.storage.create_multipart_upload(
                bucket=BUCKET, key=key, content_type="application/octet-stream"
            )
            # A completed single-part upload leaves one plain object per key.
            from app.domain.uploads import CommittedPart

            payload = b"tiny" * 16
            etag = _presigned_put(
                self.storage.presign_part_put(
                    bucket=BUCKET,
                    key=key,
                    part_number=1,
                    storage_upload_id=storage_upload_id,
                    ttl_seconds=900,
                ),
                payload,
            )
            self.storage.complete_multipart_upload(
                bucket=BUCKET,
                key=key,
                storage_upload_id=storage_upload_id,
                parts=[CommittedPart(part_number=1, etag=etag)],
            )

        deleted = self.storage.delete_prefix(bucket=BUCKET, prefix=self.prefix)
        self.assertEqual(deleted, 3)
        for index in range(3):
            self.assertIsNone(self.storage.head_object(bucket=BUCKET, key=f"{self.prefix}/scrap/{index}.bin"))


if __name__ == "__main__":
    unittest.main()
