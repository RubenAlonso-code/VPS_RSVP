"""The job progress event stream (package F1-05).

Server-Sent Events over `GET /api/v1/jobs/{job_id}/events`: the transport side of the `JobProgressBus`
port. Like `app.api.jobs` and `app.api.uploads`, this module owns no policy of its own — it translates
domain rules into HTTP and adds only the framing rules SSE needs:

- **Subscription is authorized exactly once, at connect time** (package F1-05 scope decision 4). The
  job is resolved through `JobService.get_for_actor` before the first byte is written, so a wrong
  tenant, an ownerless system job, and an unknown job are the same information-free 403 (audited with
  its real reason by the use case, like every other denial). The bus itself carries no tenant
  knowledge; topics are per job id, and this endpoint is the only reader.
- **Frames carry only the five event fields, structurally.** A progress frame's data JSON is built
  from an explicit field list of `JobProgressEvent` values — opaque ids, vocabulary values, a count,
  a timestamp. There is no free-text field to leak document text, credentials, or signed URLs into.
- **Resume is `Last-Event-ID`.** A connect without the header replays the job's full retained history
  (`PROGRESS_STREAM_START`); a connect with it replays strictly after that id. An id the bus no longer
  retains raises `JobProgressGap`, answered with exactly one `gap` frame telling the client to
  refetch — then the stream continues live from now, never by guessing a resume point.
- **The tail is kept warm and bounded.** While quiet, `: heartbeat` comment lines flow on the
  configured interval; the whole response ends at the total stream deadline so clients reconnect with
  their `Last-Event-ID` instead of holding a connection forever.

SSE is never the source of truth (ADR 0013): every frame is a best-effort hint, and the authoritative
read remains `GET /api/v1/jobs/{job_id}`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from app.api.errors import request_id_of
from app.api.security import ActorDep
from app.application.jobs import JobService
from app.application.ports import PROGRESS_STREAM_START, JobProgressBus
from app.domain.errors import AuthorizationDenied, JobProgressGap
from app.domain.jobs import Job
from app.domain.progress import JobProgressEvent
from app.settings.config import Settings, get_settings

router = APIRouter(tags=["jobs"])

_FORBIDDEN_DETAIL = "You do not have access to this resource."

# The one string a gap frame carries: a fixed instruction, never a reason. It names no ids, no
# retention sizes, nothing a client could turn into information about another tenant's stream.
_GAP_DETAIL = "The progress stream has a gap. Refetch the job state, then reconnect."


@contextmanager
def _domain_errors() -> Iterator[None]:
    """Translate the one domain failure this endpoint can produce into the documented envelope."""
    try:
        yield
    except AuthorizationDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_FORBIDDEN_DETAIL,
        ) from None


def get_job_service(request: Request) -> JobService:
    """Return the process-wide job service installed on the application state."""
    service = getattr(request.app.state, "job_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no job service was installed on the application state")
    return service


JobServiceDep = Annotated[JobService, Depends(get_job_service)]


def get_progress_bus(request: Request) -> JobProgressBus:
    """Return the process-wide progress bus installed on the application state.

    The same bus instance the job service publishes into serves the subscribers: one process
    composition, so an event can never be published to a stream nobody reads (or the reverse).
    """
    bus = getattr(request.app.state, "progress_bus", None)
    if bus is None:
        raise RuntimeError("no progress bus was installed on the application state")
    return bus


ProgressBusDep = Annotated[JobProgressBus, Depends(get_progress_bus)]

SettingsDep = Annotated[Settings, Depends(get_settings)]


def _progress_frame(stream_id: str, event: JobProgressEvent) -> str:
    """Render one progress frame. The data fields are this explicit list and nothing else."""
    data = json.dumps(
        {
            "job_id": event.job_id,
            "job_type": str(event.job_type),
            "status": str(event.status),
            "attempts": event.attempts,
            "occurred_at": event.occurred_at.isoformat(),
        },
        separators=(",", ":"),
    )
    return f"id: {stream_id}\nevent: progress\ndata: {data}\n\n"


def _gap_frame() -> str:
    """Render the gap frame: no id, so the client's next connection is a fresh one."""
    return f"event: gap\ndata: {json.dumps({'detail': _GAP_DETAIL}, separators=(',', ':'))}\n\n"


def _sse_frames(
    *,
    bus: JobProgressBus,
    job: Job,
    after: str,
    deadline_seconds: float,
    heartbeat_seconds: float,
) -> Iterator[str]:
    """Yield SSE frames for one job's progress stream until the total deadline passes.

    `after` is the resolved resume point: `PROGRESS_STREAM_START` for full history, a stream id to
    continue after, or (once a gap has been answered) `None` for live from now. Each cycle reads with
    a block bounded by the heartbeat interval, so a quiet tail produces one heartbeat per interval and
    the whole generator keeps checking the deadline — a client disconnect closes the generator the
    same way, because Starlette closes the response body iterator when the connection drops.
    """
    stream_deadline = time.monotonic() + deadline_seconds
    cursor: str | None = after
    while True:
        remaining = stream_deadline - time.monotonic()
        if remaining <= 0:
            return
        block_seconds = min(remaining, heartbeat_seconds)
        quiet = True
        try:
            for stream_id, event in bus.read(job.id, after=cursor, block_seconds=block_seconds):
                quiet = False
                cursor = stream_id
                yield _progress_frame(stream_id, event)
        except JobProgressGap:
            # Gap handling is refetch, not replay-forever (package F1-05 scope decision 5): one frame,
            # then continue live from now — a stale resume point is never guessed at.
            yield _gap_frame()
            cursor = None
            continue
        if quiet:
            yield ": heartbeat\n\n"


@router.get(
    "/api/v1/jobs/{job_id}/events",
    summary="Stream a job's progress events",
    description=(
        "Server-Sent Events for one job's transitions, as best-effort hints alongside the "
        "authoritative job status endpoint. Frames: `event: progress` with an `id:` and a data JSON of "
        "job_id, job_type, status, attempts, occurred_at; `event: gap` telling the client to refetch "
        "and reconnect; `: heartbeat` comment lines while quiet. Send `Last-Event-ID` to resume after "
        "a seen stream id (omitting it replays retained history). The stream ends on its own after "
        "ten minutes; reconnect with the last seen id. A wrong tenant, an unknown job, and an "
        "ownerless system job are the same 403 as every other job read."
    ),
    response_class=StreamingResponse,
    responses={
        status.HTTP_200_OK: {
            "description": "A text/event-stream of progress frames: rendered, not a JSON document.",
            "content": {"text/event-stream": {}},
        },
    },
)
def stream_job_progress(
    job_id: str,
    request: Request,
    context: ActorDep,
    jobs: JobServiceDep,
    bus: ProgressBusDep,
    settings: SettingsDep,
) -> StreamingResponse:
    """Authorize the subscription once at connect, then stream frames until the deadline.

    The job is resolved through the service's read use case before the response starts, so a denial
    is an ordinary documented 403 and never a frame inside a 200.
    """
    with _domain_errors():
        job = jobs.get_for_actor(actor=context.actor, job_id=job_id, request_id=request_id_of(request))
    header = (request.headers.get("last-event-id") or "").strip()
    # No header means the client wants the job's full retained history; a header resumes strictly
    # after the id it names (or is answered with a gap when the bus no longer retains it).
    after = header or PROGRESS_STREAM_START
    return StreamingResponse(
        _sse_frames(
            bus=bus,
            job=job,
            after=after,
            deadline_seconds=settings.job_progress_stream_deadline_seconds,
            heartbeat_seconds=settings.job_progress_heartbeat_seconds,
        ),
        media_type="text/event-stream",
        # Proxies must not buffer the stream; the browser must not cache it.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
