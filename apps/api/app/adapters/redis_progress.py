"""Redis Streams adapter for the `JobProgressBus` port (package F1-05 scope decision 3).

One stream per job, keyed `rsvp:progress:{job_id}`, holding at most `MAXLEN` entries (`MAXLEN ~ N`,
approximate trimming — Redis trims whole nodes, never mid-entry, and old entries go first). This gives
the plan's monotonic stream ids and `Last-Event-ID` replay without a new table: PostgreSQL job state
stays the only source of truth (ADR 0013), and the stream is a best-effort hint that a Redis restart
may legitimately lose.

This is the only module below the adapters that knows the redis client exists; the import is deferred
into `__init__` so compositions without a `redis_url` (the hermetic unit suite) never need it
installed, the same discipline the S3 adapter applies to boto3.

Entry fields carry the `JobProgressEvent` values — job type and status vocabulary values, attempt
count, timestamp — and nothing else. The job id is the stream key itself; there is no free-text field,
so document text, credentials, and signed URLs are structurally absent from the stream.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any, cast

from app.application.ports import PROGRESS_STREAM_START
from app.domain.errors import JobProgressGap
from app.domain.jobs import JobStatus, JobType
from app.domain.progress import JobProgressEvent

MAX_STREAM_LENGTH = 1000

# redis-py types its sync client's returns as `Awaitable[Any] | Any` unions (one class serves both
# clients). These casts pin the sync shapes the adapter actually receives.
_XInfoStream = dict[str, Any]
_XReadResult = list[tuple[str, list[tuple[str, dict[str, Any]]]]]


def progress_key(job_id: str) -> str:
    """The Redis key of one job's progress stream."""
    return f"rsvp:progress:{job_id}"


class RedisProgressBus:
    """A `JobProgressBus` backed by Redis Streams, one stream per job."""

    def __init__(self, redis_url: str, *, maxlen: int = MAX_STREAM_LENGTH) -> None:
        if maxlen <= 0:
            raise ValueError("maxlen must be positive")
        # Deferred import: compositions without a configured redis_url never touch redis.
        import redis

        self._redis = redis.Redis.from_url(redis_url, decode_responses=True)
        self._maxlen = maxlen

    # ------------------------------------------------------------------ port

    def publish(self, job_id: str, event: JobProgressEvent) -> str:
        stream_id = cast(
            "str",
            self._redis.xadd(
                progress_key(job_id),
                fields={
                    "job_type": event.job_type.value,
                    "status": event.status.value,
                    "attempts": str(event.attempts),
                    "occurred_at": event.occurred_at.isoformat(),
                },
                maxlen=self._maxlen,
                approximate=True,
            ),
        )
        return stream_id

    def read(
        self,
        job_id: str,
        *,
        after: str | None = None,
        block_seconds: float | None = None,
        max_events: int = 100,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        """Yield `(stream_id, event)` pairs per the `JobProgressBus` contract."""
        key = progress_key(job_id)
        if after is None:
            # Live from now: XREAD's `$` special id waits for entries newer than the call.
            return self._follow(job_id, key, "$", block_seconds, max_events)
        cursor = PROGRESS_STREAM_START if after == PROGRESS_STREAM_START else self._resolved_cursor(key, after)
        return self._replay_then_follow(job_id, key, cursor, block_seconds, max_events)

    # ------------------------------------------------------------------ internals

    def _resolved_cursor(self, key: str, after: str) -> str:
        """Validate `after` against the stream's retention window, raising `JobProgressGap` when unknown.

        An id is known when the stream still retains it (at or after the first entry) or when it was
        generated but every entry has since been trimmed. An id below the first entry was trimmed; an
        id above the last generated one never existed. Either way the consumer must refetch, not guess.
        """
        asked = _parse_stream_id(after)
        import redis  # deferred, like __init__: only the resume path needs the error type

        try:
            info = cast("_XInfoStream", self._redis.xinfo_stream(key))
        except redis.ResponseError:
            # A stream that does not exist never saw the id (or lost all of it): gap either way.
            raise JobProgressGap() from None
        first_entry = info.get("first-entry")
        first_id = first_entry[0] if first_entry is not None else None
        last_generated = info.get("last-generated-id")
        asked = _parse_stream_id(after)
        if first_id is None:
            # No entry survives; only the last id ever generated is still a valid resume point.
            if last_generated is not None and asked >= _parse_stream_id(last_generated):
                return after
            raise JobProgressGap()
        if asked < _parse_stream_id(first_id):
            raise JobProgressGap()
        if last_generated is not None and asked > _parse_stream_id(last_generated):
            raise JobProgressGap()
        return after

    def _replay_then_follow(
        self,
        job_id: str,
        key: str,
        cursor: str,
        block_seconds: float | None,
        max_events: int,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        emitted = 0
        # Exclusive range: strictly after the resume point. Available since Redis 6.2, which the
        # `last-generated-id` check above already requires.
        replayed = cast(
            "list[tuple[str, dict[str, Any]]]",
            self._redis.xrange(key, min=f"({cursor}", max="+", count=max_events),
        )
        last_id = cursor
        for stream_id, fields in replayed:
            yield stream_id, self._to_event(job_id, stream_id, fields)
            last_id = stream_id
            emitted += 1
        if emitted >= max_events:
            return
        yield from self._follow(job_id, key, last_id, block_seconds, max_events - emitted)

    def _follow(
        self,
        job_id: str,
        key: str,
        cursor: str,
        block_seconds: float | None,
        max_events: int,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        deadline = None if block_seconds is None else time.monotonic() + block_seconds
        emitted = 0
        last_id = cursor
        while emitted < max_events:
            if deadline is None:
                result = cast("_XReadResult", self._redis.xread({key: last_id}, count=max_events - emitted))
                if not result:
                    return
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                # BLOCK 0 would block forever; the deadline is the contract's tail.
                result = cast(
                    "_XReadResult",
                    self._redis.xread({key: last_id}, count=max_events - emitted, block=int(remaining * 1000)),
                )
                if not result:
                    return  # the tail went quiet past the deadline: this read is done
            for _, entries in result:
                for stream_id, fields in entries:
                    yield stream_id, self._to_event(job_id, stream_id, fields)
                    last_id = stream_id
                    emitted += 1
                    if emitted >= max_events:
                        return

    @staticmethod
    def _to_event(job_id: str, stream_id: str, fields: dict[str, Any]) -> JobProgressEvent:
        return JobProgressEvent(
            job_id=job_id,
            job_type=JobType(fields["job_type"]),
            status=JobStatus(fields["status"]),
            attempts=int(fields["attempts"]),
            occurred_at=datetime.fromisoformat(fields["occurred_at"]),
        )


def _parse_stream_id(value: str) -> tuple[int, int]:
    """Convert a Redis stream id to its (milliseconds, sequence) pair for numeric comparison.

    Lexicographic comparison of `<ms>-<seq>` strings is wrong across different millisecond widths, so
    retention checks compare numerically.
    """
    milliseconds, _, sequence = value.partition("-")
    return int(milliseconds), int(sequence) if sequence else 0
