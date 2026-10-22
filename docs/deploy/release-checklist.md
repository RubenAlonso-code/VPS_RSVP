# Release checklist (F9-03, ADR 0049)

The release process for the RSVP pilot deployment: one host, compose, the production overlay over
the host overlay. Every step names the command that performs it; a step that cannot name a command
is a wish, not a step. There is no image registry yet — rollback is retag-and-redeploy on the host
by git sha. Operator pendings (untracked CI/CD, registry, broader environment validation) are listed
at the end.

## Before the release

1. **Gates.** `make ci` green on the release commit (checks, lint, typecheck, all suites,
   contract check, secrets scan, dependency audit). No release from a branch whose candidate
   diff has not been reviewed.
2. **Pin the release identity.** Record the git sha — it names the release for the rest of this
   document (`RELEASE_SHA`).
3. **Backup checkpoint.** A release that runs migrations touches the database. Confirm a fresh
   encrypted backup exists and verifies: `make backup && make verify-backup` (F9-04, ADR 0050),
   and run `make check-consistency` — 0 defects is the gate. Retention is 30 days; the exercise
   records under `docs/deploy/backup-exercises/` document the rehearsed restore path.

## Deploy

4. **Tag the images.** Build names the images `rsvp-api` and `rsvp-web`. Keep the sha-tagged copy
   of the PREVIOUS release before building:
   `docker tag rsvp-api rsvp-api:<PREV_SHA> && docker tag rsvp-web rsvp-web:<PREV_SHA>`
   (skip on the very first release — rollback then means redeploying that commit and building).
5. **Deploy.** `make up-prod` — the production overlay builds, runs the `migrate` one-shot
   (`alembic upgrade head`, once per deploy, idempotent), and starts `api`/`worker` only after it
   completed successfully. `web`, `proxy` and the data services come up as usual.
6. **Verify health and observability.**
   - `make health` (per-service health + entrypoint end to end).
   - `curl -fsS localhost:8080/api/healthz` and `curl -fsS localhost:8080/api/metricsz` answer 200.
   - `docker compose ps` — every service healthy; `migrate` exited 0.
   - Log in once and read one document — the reader path is the user-visible acceptance.
7. **Secrets stayed out of the images.** `make secrets` scans git history; confirm the built images
   carry no env file or credential: the Dockerfiles copy only code and dependencies, and
   `docker run --rm rsvp-api env` shows no `.env`-sourced secret beyond what compose injected
   at runtime. A baked secret blocks the release.

## If the release fails

8. **Failed migration → the app stays down, visibly.** If `migrate` exits non-zero, `api` and
   `worker` never start (`service_completed_successfully` is not met). Confirm:
   `docker compose logs migrate` shows the error; `make health` shows api/worker not running.
   Do NOT restart repeatedly — fix forward with a new release, or roll back (step 9). A failed
   migration with the app stopped is safe: forward-only migrations mean no partial schema was
   consumed by an older app.
9. **Rollback to the previous release.** From a state the previous release never saw:
   - App-level (bad code, healthy schema — the usual case):
     `docker tag rsvp-api:<PREV_SHA> rsvp-api && docker tag rsvp-web:<PREV_SHA> rsvp-web \
      && make up-prod-no-build`.
     `--no-build` is essential: `make up-prod` would REBUILD from the working tree and silently
     overwrite the image you just retagged (found by the F9-03 rollback rehearsal).
     The database stays: the additive-migrations policy (forward-only deployments) keeps older app
     versions compatible with a newer schema. Do not run `alembic downgrade` as part of a rollback.
   - If the previous release's images were not tagged (step 4 skipped): rebuild from
     `<PREV_SHA>`, then proceed as above.
10. **Post-rollback verification.** Repeat step 6. Then open an incident note referencing the
    release sha, the failing symptom, and `docs/runbooks/` entry that matches it.

## Scheduled drills (before each pilot phase)

11. **Failed-migration rehearsal.** On a throwaway database (schema tests style): add a migration
    that intentionally fails, run `make up-prod`, and verify the outcome of step 8 — app down,
    failure visible in `migrate` logs, data services unaffected. Remove the migration afterwards.
12. **Rollback rehearsal.** Deploy the current release, then perform step 9 to the previous sha
    and back. Confirms the tags exist, the overlay is deterministic, and the stack re-enters
    service both ways.

## Operator pendings (not done in F9-03)

- Image registry and unattended CI/CD: today builds are host-local; a registry is adopted when a
  second host appears.
- Kubernetes: deliberately not adopted (plan note — only with operational need and ownership).
- Automated backups and consistency checks: F9-04.
- Broader production environment validation beyond the cookie invariant (model budgets, OCR
  enablement posture): documented at adoption time in ADR 0049's consequences.

## Drill records

- **2026-10-22 — Rollback rehearsal (F9-05 T4, step 12).** Deployed the feature HEAD
  (`9725e74`, images tagged `rsvp-api:9725e74` / `rsvp-web:9725e74`), rolled back to the previous
  release (`269bbea`) with the retag + `up-prod-no-build` path, then rolled forward again.
  Both directions: all seven services healthy, `healthz`/`metricsz` 200, running image identity
  verified with `docker inspect` against the retagged sha. Functional probe on the new release:
  60-paragraph document ingest → `ready` → content 200 (the F9-05 ingestion-order fix live).
