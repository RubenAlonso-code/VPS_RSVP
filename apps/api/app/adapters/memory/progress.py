"""In-memory job progress bus, for tests and offline development.

Same semantics as the Redis Streams adapter behind the same `JobProgressBus` port (package F1-05
scope decision 3): per-job streams of `JobProgressEvent`, bus-assigned monotonic stream ids, bounded
per-job history, replay from a last-seen id, and a blocking tail. Nothing here is durable — a process
restart loses every stream, exactly like every other in-memory adapter in this package.

The stream id is a zero-padded process-wide counter, so lexicographic order equals numeric order and
replay comparisons stay trivial. Ids are assigned under a lock at publish time, so two publishers
can never observe the same id.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Iterator

from app.application.ports import PROGRESS_STREAM_START
from app.domain.errors import JobProgressGap
from app.domain.progress import JobProgressEvent

# History bound, mirroring the Redis adapter's MAXLEN so the two adapters drop old events the same way.
DEFAULT_HISTORY_PER_JOB = 1000

_STREAM_ID_WIDTH = 20


class InMemoryJobProgressBus:
    """A `JobProgressBus` that keeps every stream in the process."""

    def __init__(self, *, history_per_job: int = DEFAULT_HISTORY_PER_JOB) -> None:
        if history_per_job <= 0:
            raise ValueError("history_per_job must be positive")
        self._history_per_job = history_per_job
        self._history: dict[str, deque[tuple[str, JobProgressEvent]]] = {}
        self._counter = 0
        self._lock = threading.Lock()
        self._published = threading.Condition(self._lock)

    # ------------------------------------------------------------------ port

    def publish(self, job_id: str, event: JobProgressEvent) -> str:
        if event.job_id != job_id:
            raise ValueError(f"event names job {event.job_id!r} but was published to stream {job_id!r}")
        with self._published:
            self._counter += 1
            stream_id = str(self._counter).zfill(_STREAM_ID_WIDTH)
            self._history.setdefault(job_id, deque(maxlen=self._history_per_job)).append((stream_id, event))
            self._published.notify_all()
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
        cursor = self._current_counter() if after is None else self._resolved_start(job_id, after)
        return self._follow(job_id, cursor, block_seconds, max_events)

    # ------------------------------------------------------------------ test surfaces

    def history(self, job_id: str) -> tuple[tuple[str, JobProgressEvent], ...]:
        """The retained `(stream_id, event)` pairs for one job, oldest first."""
        with self._lock:
            return tuple(self._history.get(job_id, ()))

    # ------------------------------------------------------------------ internals

    def _current_counter(self) -> int:
        with self._lock:
            return self._counter

    def _resolved_start(self, job_id: str, after: str) -> int:
        """Convert an `after` id to a numeric cursor, raising `JobProgressGap` when unknown."""
        if after == PROGRESS_STREAM_START:
            return 0
        with self._lock:
            known = any(stream_id == after for stream_id, _ in self._history.get(job_id, ()))
        if not known:
            raise JobProgressGap()
        return int(after)

    def _follow(
        self,
        job_id: str,
        cursor: int,
        block_seconds: float | None,
        max_events: int,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        deadline = None if block_seconds is None else time.monotonic() + block_seconds
        emitted = 0
        while emitted < max_events:
            ready: list[tuple[str, JobProgressEvent]] = []
            with self._lock:
                for stream_id, event in self._history.get(job_id, ()):
                    if int(stream_id) > cursor:
                        cursor = int(stream_id)
                        ready.append((stream_id, event))
            for pair in ready:
                yield pair
                emitted += 1
                if emitted >= max_events:
                    return
            if deadline is None:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            with self._published:
                self._published.wait(timeout=remaining)
