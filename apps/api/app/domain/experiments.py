"""Control-group experiment assignment by stable hashing (F8-01, ADR 0043 D8).

Pure contract only: a deterministic bucket per (experiment, reader). A control-bucket reader
keeps the complete fixed-mode product path; F8-02 consults `is_control` before applying any
decision. No experiment infrastructure lives here.
"""

import hashlib

from app.domain.errors import InvalidValue

CONTROL_BUCKET = 0


def assign(reader_key: str, experiment_id: str, buckets: int) -> int:
    """Deterministically map a reader to a bucket in [0, buckets); stable across processes."""
    if buckets < 1:
        raise InvalidValue(f"buckets must be >= 1, got {buckets}")
    digest = hashlib.sha256(f"{experiment_id}:{reader_key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % buckets


def bucket_of(reader_key: str, experiment_id: str, buckets: int) -> int:
    """Alias of `assign` for readable call sites that want the bucket, not the decision."""
    return assign(reader_key, experiment_id, buckets)


def is_control(reader_key: str, experiment_id: str, buckets: int) -> bool:
    """True when the reader sits in the control bucket: decisions may be logged, never applied."""
    return assign(reader_key, experiment_id, buckets) == CONTROL_BUCKET
