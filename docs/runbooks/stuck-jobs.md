# Runbook: stuck jobs (alert A1)

**Owner:** API maintainers · **Severity:** warning · **User impact:** uploads/processing visibly delayed; nothing is lost — the row is the source of truth.

## Symptoms

- Alert A1: a job is `queued` > 15 min or `claimed`/`running` > 30 min with no `job_progress` event.
- Users report an upload or enrichment that never finishes; the UI keeps showing the job as pending.

## Diagnosis

1. Find the job: filter `rsvp.events` on the user's `request_id`, or query the jobs table by `status IN ('queued','claimed','running')` and `updated_at` older than the thresholds.
2. Read its stream: every transition emitted a `job_progress` event (`job_id`, `job_type`, attempt count, status). A missing event after `queued` means the worker never claimed it; an event stuck at `running` means the worker died mid-attempt.
3. Check the worker fleet: `docker compose ps worker`, and the worker logs around the job's last event timestamp. Celery workers that died mid-claim leave the row `claimed` with no terminal transition.
4. Check the queue transport (Redis) health: `docker compose ps redis`; Redis Streams carry progress, the Celery broker carries work.

## Remediation

- Worker crashed mid-claim: restart the worker. The job's attempt accounting decides recovery — a `failed` state with attempts remaining can be retried through the service's `retry` operation; a `claimed` row whose worker is confirmed dead is released by the same path.
- Queue backpressure (many jobs `queued`): scale workers or slow the intake; do not raise attempt ceilings to fake progress.
- Redis down: restore Redis first (progress streams are best-effort, but the Celery broker is not); the job row survives in PostgreSQL.

## Escalation

Not resolved in 1 hour, or the same job type sticks repeatedly: escalate to operations with the `job_id`, its event trace, and the worker log window. Repeated stuck jobs of one type indicate a worker defect — file it with the trace attached.

## Notes

- Job state in PostgreSQL is the only source of truth; progress streams are best-effort hints (ADR 0013). Never "fix" state from a stream.
- Attempt ceilings are policy: `MAX_ATTEMPTS_CEILING` bounds every job; raising them is a decision, not a remedy.
