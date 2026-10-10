"""Job endpoints: enqueue an asynchronous job and read its authoritative state.

These are the transport for the job use cases (`app.application.jobs`), in the same mold as
`app.api.uploads`: no policy lives here. The state machine, the idempotency contract, and the
authorization rule live in the service; this module translates domain failures into the documented
error envelope, in one place (`_domain_errors`), so a new endpoint cannot invent its own status for a
failure another endpoint already classifies.

The enqueue is idempotent by contract (package F1-04 scope decision 3): a client may supply an
idempotency key, and the same `(job_type, key)` pair always returns the same job. When no key is
supplied the server derives one from the request's correlation id, so a client that retries while
keeping its `X-Request-ID` still collapses onto one job. The response names the job id and the state
the row was left in; delivery is the broker's business and is never reflected here.

The status read goes through the service's read use case, never a repository, so the ownership rule —
the job must belong to the actor's tenant, and ownerless system jobs are nobody's — is enforced exactly
where every other job rule is. A wrong tenant, an unknown identifier, and an ownerless job are the same
403, for the same reason as everywhere else in this codebase.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.errors import request_id_of
from app.api.schemas import EnqueueJobRequest, JobEnqueued, JobStatusResponse
from app.api.security import ActorDep, WriterDep
from app.application.jobs import JobService
from app.domain.errors import AuthorizationDenied, InvalidJobState, InvalidValue
from app.domain.jobs import Job

router = APIRouter(tags=["jobs"])

_FORBIDDEN_DETAIL = "You do not have access to this resource."


@contextmanager
def _domain_errors() -> Iterator[None]:
    """Translate domain failures into the documented envelope, in one place.

    Order matters: `InvalidJobState` is an `InvalidValue`, so the state-machine refusal is matched
    first — a guarded transition is a conflict, not a validation error. The security-relevant failure
    carries a fixed, reason-free detail; the caller's-own-input failures carry the domain's message.
    """
    try:
        yield
    except AuthorizationDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_FORBIDDEN_DETAIL,
        ) from None
    except InvalidJobState:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The job is not in a state that allows this operation.",
        ) from None
    except InvalidValue as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None


def get_job_service(request: Request) -> JobService:
    """Return the process-wide job service installed on the application state."""
    service = getattr(request.app.state, "job_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no job service was installed on the application state")
    return service


JobServiceDep = Annotated[JobService, Depends(get_job_service)]


def _derived_idempotency_key(tenant_id: str, user_id: str, request_id: str) -> str:
    """Derive a stable, bounded idempotency key for a client that did not supply one.

    The key is a hash, not a concatenation: a caller-supplied request id can be 128 characters, and a
    concatenation could overflow the 200-character column the domain normalizes against. Keeping the
    caller's `X-Request-ID` through the middleware means a retried request with the same header
    derives the same key and collapses onto the same job — the idempotency the client asked for by
    retrying safely, without having to mint keys itself.
    """
    digest = hashlib.sha256(f"{tenant_id}:{user_id}:{request_id}".encode()).hexdigest()
    return f"derived:{digest}"


def _job_enqueued(job: Job) -> JobEnqueued:
    return JobEnqueued(job_id=job.id, job_type=str(job.job_type), status=str(job.status))


@router.post(
    "/api/v1/jobs",
    status_code=status.HTTP_201_CREATED,
    response_model=JobEnqueued,
    summary="Enqueue a diagnostic job",
    description=(
        "Queues a diagnostic job owned by the calling user's tenant and returns its identifier and "
        "status. Supply an idempotency key to make retries collapse onto one job; without one, a key "
        "is derived from the request's correlation id. A duplicate enqueue returns the existing job "
        "(200), not a second one."
    ),
)
def enqueue_job(
    payload: EnqueueJobRequest | None,
    request: Request,
    response: Response,
    context: WriterDep,
    jobs: JobServiceDep,
) -> JobEnqueued:
    """Enqueue the job, or return the job an earlier enqueue with the same key already created."""
    request_id = request_id_of(request)
    key = (
        payload.idempotency_key
        if payload is not None and payload.idempotency_key is not None
        else _derived_idempotency_key(context.actor.tenant_id, context.actor.user_id, request_id)
    )
    # A read-only peek, only to tell "created" (201) from "collapsed onto an existing job" (200) in
    # the status code; the idempotency decision itself stays in the service, which re-checks against
    # the storage-level uniqueness that makes it trustworthy under a concurrent enqueue.
    if jobs.find_by_idempotency_key(job_type="diagnostic", idempotency_key=key) is not None:
        response.status_code = status.HTTP_200_OK
    with _domain_errors():
        job = jobs.enqueue(
            job_type="diagnostic",
            idempotency_key=key,
            tenant_id=context.actor.tenant_id,
            correlation_id=request_id,
            request_id=request_id,
        )
    return _job_enqueued(job)


@router.get(
    "/api/v1/jobs/{job_id}",
    response_model=JobStatusResponse,
    summary="Describe the state of a job",
    description=(
        "Returns the calling user's view of one job: the authoritative PostgreSQL state, never the "
        "broker's. A job from another tenant, an unknown identifier, and an ownerless system job are "
        "the same 403."
    ),
)
def job_status(
    job_id: str,
    request: Request,
    context: ActorDep,
    jobs: JobServiceDep,
) -> JobStatusResponse:
    """Return the job's state, denying a stranger's, an ownerless, and an unknown job identically."""
    with _domain_errors():
        job = jobs.get_for_actor(actor=context.actor, job_id=job_id, request_id=request_id_of(request))
    return JobStatusResponse(
        job_id=job.id,
        job_type=str(job.job_type),
        status=str(job.status),
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        created_at=job.created_at.isoformat(),
        started_at=job.started_at.isoformat() if job.started_at else None,
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
        last_error=job.last_error,
    )
