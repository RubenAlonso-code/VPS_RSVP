"""Backup object export (F9-04 S1, ADR 0050 D2).

`python -m app.backup_objects` streams the bucket as a gzip tar on stdout: one member per object,
deterministic (sorted by key), streamed — objects are immutable once an upload completes (F1-03),
so there are no torn reads and no need to hold anything whole. The export never includes secrets;
it reads only through the ObjectStorage port.
"""

from __future__ import annotations

import io
import tarfile
import unittest
from unittest import TestCase

from app.adapters.memory.storage import InMemoryObjectStorage
from app.backup_objects import write_backup_tar

_BUCKET = "rsvp-private"


def _storage_with_objects() -> InMemoryObjectStorage:
    storage = InMemoryObjectStorage()
    for key, data in [
        ("b.txt", b"beta"),
        ("a/c.bin", bytes(range(256)) * 4),
        ("a.txt", b"alpha"),
    ]:
        storage.put_object(bucket=_BUCKET, key=key, data=data, content_type="application/octet-stream")
    return storage


class BackupObjectExport(TestCase):
    def test_tar_members_are_sorted_and_complete(self) -> None:
        buffer = io.BytesIO()
        write_backup_tar(_storage_with_objects(), bucket=_BUCKET, out=buffer)
        buffer.seek(0)
        with tarfile.open(fileobj=buffer, mode="r:gz") as tar:
            names = tar.getnames()
        self.assertEqual(names, ["a.txt", "a/c.bin", "b.txt"])

    def test_member_contents_match_the_objects(self) -> None:
        storage = _storage_with_objects()
        buffer = io.BytesIO()
        write_backup_tar(storage, bucket=_BUCKET, out=buffer)
        buffer.seek(0)
        with tarfile.open(fileobj=buffer, mode="r:gz") as tar:
            extracted = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        self.assertEqual(extracted["a.txt"], b"alpha")
        self.assertEqual(extracted["a/c.bin"], bytes(range(256)) * 4)
        self.assertEqual(extracted["b.txt"], b"beta")

    def test_export_is_repeatable_byte_for_byte(self) -> None:
        first = io.BytesIO()
        second = io.BytesIO()
        write_backup_tar(_storage_with_objects(), bucket=_BUCKET, out=first)
        write_backup_tar(_storage_with_objects(), bucket=_BUCKET, out=second)
        self.assertEqual(first.getvalue(), second.getvalue())


if __name__ == "__main__":
    unittest.main()
