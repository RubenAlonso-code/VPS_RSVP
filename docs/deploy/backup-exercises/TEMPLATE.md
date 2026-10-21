# Backup exercise record — TEMPLATE

Copy this file to `docs/deploy/backup-exercises/<date>-<stamp>.md` and fill every section from
observed output. An exercise with an empty field is not a completed exercise: the plan's acceptance
is restore demonstrated, not assumed (F9-04 S7, ADR 0050 D6). Attach nothing with secrets — the
backup stays encrypted, the key never appears here.

```markdown
# Backup exercise — <YYYY-MM-DD>

- **Backup stamp:** <backups/<stamp>>
- **Type:** isolated drill | in-place disaster recovery
- **Operator:** <name>
- **Backup git sha:** <from backups/<stamp>/git.sha>

## Verification

- `make verify-backup DIR=backups/<stamp>` output summary: <OK / failing entry>
- Backup JSON format field: rsvp-backup-v1 (yes/no)

## Restore

- Throwaway database name: rsvp_restore_drill (or the real one for in-place)
- psql restore exit code: <0>
- Objects restored: <N> (prefix `drill/<stamp>/` or none)
- Byte-identical verification: <X/Y> objects (paste the checker's final line)

## Measured RTO (wall clock, per step — this is the number we quote)

- DB restore: <mm:ss>
- Objects restore: <mm:ss>
- Verification: <mm:ss>
- Total: <mm:ss>

## Consistency checker on the restored state

- `make check-consistency` (or the drill comparison): <0 defects / paste defect lines>

## Defects found and what was fixed

- <none, or one line each>

## Follow-ups

- <none, or one line each>
```
