"""Job progress events: what a subscriber to a job's progress stream may learn.

Package F1-05. A progress event is a best-effort hint that a job changed state — PostgreSQL job state
stays the only source of truth (package F1-04 scope decision 1, ADR 0013), and SSE is never authority.

The payload policy is **structural, not aspirational**: this dataclass has no free-text field. A
progress event can carry the job's opaque id, its type and status vocabulary values, the attempt
count, and a timestamp — and nothing else, because there is nowhere else for document text,
credentials, or signed URLs to go. Anything richer must pass a security review of this module first,
not of the adapters that serialize it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.domain.jobs import JobStatus, JobType


@dataclass(frozen=True, slots=True)
class JobProgressEvent:
    """One job transition, as a subscriber to the progress stream may see it.

    `occurred_at` is timezone-aware UTC, as every datetime crossing these boundaries is. The stream
    identifier that orders this event within its job's stream is assigned by the `JobProgressBus`
    adapter at publish time, not by the domain: ordering is a transport concern, and the domain does
    not guess at transport formats.
    """

    job_id: str
    job_type: JobType
    status: JobStatus
    attempts: int
    occurred_at: datetime
