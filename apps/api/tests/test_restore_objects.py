"""Backup object restore (F9-04 S3, ADR 0050 D4).

`python -m app.restore_objects` reads the export tar (as produced by `app.backup_objects`) on
stdin and writes each member back through the ObjectStorage port — into a throwaway bucket/prefix
for the drill, into the real bucket only for an actual disaster. Round-trip property: exporting a
bucket and restoring it into an empty one reproduces every key with byte-identical content.
"""

from __future__ import annotations

import gzip
import io
import tarfile
import unittest
from unittest import TestCase

from app.adapters.memory.storage import InMemoryObjectStorage
from app.backup_objects import write_backup_tar
from app.restore_objects import read_restore_tar

_BUCKET = "rsvp-private"


class RestoreRoundTrip(TestCase):
    def test_restored_objects_match_the_originals(self) -> None:
        source = InMemoryObjectStorage()
        for key, data in [("a.txt", b"alpha"), ("d/c.bin", bytes(range(256)) * 3)]:
            source.put_object(bucket=_BUCKET, key=key, data=data)
        target = InMemoryObjectStorage()
        buffer = io.BytesIO()
        write_backup_tar(source, bucket=_BUCKET, out=buffer)
        buffer.seek(0)
        read_restore_tar(target, bucket=_BUCKET, tar_file=buffer)
        for key, data in [("a.txt", b"alpha"), ("d/c.bin", bytes(range(256)) * 3)]:
            self.assertEqual(target.head_object(bucket=_BUCKET, key=key) is not None, True, key)
            self.assertEqual(b"".join(target.stream_object(bucket=_BUCKET, key=key, chunk_size=64)), data)

    def test_empty_tar_restores_nothing(self) -> None:
        target = InMemoryObjectStorage()
        buffer = io.BytesIO()
        gz = gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0)
        with tarfile.open(fileobj=gz, mode="w|"):
            pass
        gz.close()
        buffer.seek(0)
        read_restore_tar(target, bucket=_BUCKET, tar_file=buffer)
        self.assertEqual(list(target.list_keys(bucket=_BUCKET, prefix="")), [])


if __name__ == "__main__":
    unittest.main()
