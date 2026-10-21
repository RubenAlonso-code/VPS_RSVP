# Runbook: data inconsistency (alert A3)

**Owner:** API maintainers + operations · **Severity:** critical · **User impact:** potential data loss or wrong content served; treat as the highest-priority observability event.

## Symptoms

- Alert A3: the consistency checker (F9-04) reports missing or orphan objects, or a DB/object reference mismatch. Until F9-04 lands, this alert fires from manual checks only.
- User reports: a document that exists but fails to render, or canonical text that does not match the original.

## Diagnosis

1. Freeze scope: identify the affected `resource_id`s and tenants. Do not delete anything while diagnosing — deletion during an inconsistency investigation can turn loss into permanent loss.
2. Determine the direction: object missing (DB row references an absent stored file) or object orphaned (stored file with no DB row). The DB is authoritative for what *should* exist; object storage is authoritative for what *does*.
3. Check the deletion path first: was a deletion job running or failed around the mismatch window? Deletion (F2-05) removes originals, canonical content, and derived artifacts — a partially applied deletion is the prime suspect.
4. Check for restore/import activity: a recent restore (F9-04) applied without its consistency pass can orphan or miss objects.

## Remediation

- Missing object with an intact DB row: re-ingest the document from the user's source if the user can supply it; otherwise mark the document failed with an honest user-facing reason.
- Orphaned object with no DB row: quarantine (move to a review location), never delete immediately — it may be the only surviving copy.
- Partial deletion: re-run the deletion flow for the affected document after root-causing; record what remained in the audit trail.

## Escalation

Any confirmed data loss: escalate to operations immediately with the affected ids, the audit-event window, and the direction of the mismatch. This runbook does not authorize silent repair — data-loss events get an explicit postmortem record.

## Notes

- The `audit_events` table is the evidence base: deletions, export, and lifecycle events carry `request_id`, actor, and resource ids.
- Backups are outside this repository's scope; their retention and erase cycles are operator policy (see `docs/security/privacy-retention.md` and threat-model T18).
