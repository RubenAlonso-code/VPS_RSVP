# Runbook: deletion failure (alert A6)

**Owner:** API maintainers + operations · **Severity:** critical · **User impact:** erasure promises at risk — a failed deletion is a privacy exposure, not a convenience bug.

## Symptoms

- Alert A6: a deletion job reached `failed`/`dead`, or a deletion audit event recorded failure.
- A user report that deleted content is still reachable.

## Diagnosis

1. Identify the deletion request: audit events (`action` starting with the deletion verbs) carry actor, tenant, resource ids, and `request_id`; the trace gives every step the flow attempted.
2. Determine what completed and what did not: document deletion (F2-05) removes originals (object storage), canonical content, tokens, and derived artifacts; analytics deletion (F5-06) clears aggregates. The failure is in whichever leg lacks its audit record or its success event.
3. Check for the classic causes: object-storage outage during the storage leg (the object remained), a dependency failure mid-flow (DB error), or a job ceiling exhausted on a retry loop.

## Remediation

- Root-cause first, then re-run the deletion for the affected resources. Deletion is idempotent at the flow level; a re-run that finds nothing to delete is a successful no-op.
- If re-runs keep failing on the same leg: quarantine the affected resources (block reads/serves) while operations investigates — serving deletable content after a failed erasure attempt is worse than a temporary unavailability.
- User communication: the requesting user gets an honest status. Do not report an erasure as complete until the audit trail shows every leg succeeded.

## Escalation

Immediate escalation to operations on any A6: this is a privacy commitment (see `docs/security/privacy-retention.md`). If content remained served after a user-visible deletion, treat as sev-1: revoke exposure first (quarantine), repair second, postmortem third.

## Notes

- Deletion events are append-only audit rows; they are the record that an erasure happened and what it covered.
- Backups retain deleted data for the 30-day retention window (F9-04, ADR 0050 D6, privacy doc): a completed deletion erases the live copy immediately, and the data ages out of encrypted backups as the daily backup cycles out of retention — say exactly that if a user asks.
