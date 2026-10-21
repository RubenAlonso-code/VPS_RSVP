# Runbook: dead letters (alert A2)

**Owner:** API maintainers · **Severity:** warning · **User impact:** the work item failed permanently; the user sees a failed outcome and may retry manually.

## Symptoms

- Alert A2: any job entered `dead` — attempts exhausted the ceiling. Dead is deliberate, not a crash: the explicit dead-letter state after the final failed attempt.

## Diagnosis

1. Query the job row: `status='dead'`, `last_error` (bounded, redacted — reason-class only, never content), `attempts`, `job_type`, `request_id`.
2. Reconstruct the attempt history from `rsvp.events` (`job_progress` events per transition) and the durable `audit_events` for the enqueue/cancel/refusal reasons.
3. Classify the last error: parser/OCR refusal (input-shaped), provider/gateway refusal (A4 path), infrastructure (storage, Redis), or bug (stack trace).

## Remediation

- Input-shaped refusals (malformed document, unsupported feature): no action on the job — the refusal is correct behavior. Check whether the format matrix (F4) already covers the shape; otherwise file it as a candidate fixture.
- Infrastructure failure: fix the infrastructure, then re-queue the work as a new job (a `dead` job is not re-armed in place; retries are a service decision gated by attempt ceilings while the job is `failed`, not `dead`).
- Bug: treat as sev-2; the trace (`request_id` + `job_id`) is the reproduction seed.

## Escalation

More than a handful of dead jobs of the same type in a day, or any dead job on the deletion path (that is A6, critical): escalate immediately with the classification above.

## Notes

- Dead letters are the system refusing to thrash: the ceiling exists so one bad item cannot loop forever.
- `last_error` is redacted at the entry point; if it looks empty or generic, the reason lived in audit events, not the row.
