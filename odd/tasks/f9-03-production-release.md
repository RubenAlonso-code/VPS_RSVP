# F9-03 — Production deployment and release process

Production Compose baseline with honest per-service hardening, a controlled migration release job,
fail-closed production configuration, and a rehearsed release/rollback checklist. Scope: "Esencial
verificable" (tenth consecutive choice). Operator pendings: image registry, unattended CI/CD,
Kubernetes (plan: not without ownership), broader environment validation.

## Specs

- **S1** — "Production Compose baseline" as an overlay: `infra/compose/prod.yaml` applies on top of
  `compose.yaml` via the existing `COMPOSE_EXTRA_FILES` mechanism; same topology and images as local,
  deltas only (D1).
- **S2** — Image hardening in the overlay: api, worker, web, proxy run `cap_drop: ALL` +
  `no-new-privileges` + read-only rootfs with tmpfs `/tmp`; postgres, redis, garage get
  `no-new-privileges` and keep entrypoint-needed capabilities, with the reason commented per service (D2).
- **S3** — "Migrations run once under control": a one-shot `migrate` service (same api image,
  `alembic upgrade head`, `restart: "no"`) gates `api` and `worker` with
  `condition: service_completed_successfully`; a failed migration leaves the app down, not half-up (D3).
- **S4** — Fail-closed production configuration: `app_env == "production"` with
  `session_cookie_secure == false` refuses to start; local defaults unchanged; the prod overlay sets
  `SESSION_COOKIE_SECURE: true` (D4).
- **S5** — "No `.env` or plaintext secret is baked into an image": verified on the built images
  during rehearsal, backed by `make secrets` and the Dockerfiles referencing no `.env` (D5).
- **S6** — Release checklist with rehearsed failure paths: `docs/deploy/release-checklist.md`
  documents build/tag-by-git-sha, deploy, health+observability verification, failed-migration drill
  ("app stays down and visible"), and prior-version rollback by retag ("previous compatible version
  can be restored", database forward-only) (D6).
- **S7** — Verification per plan: deploy with the prod overlay on the live host; failed-migration
  rehearsal; prior-version rollback rehearsal; gates (`make ci`) stay green.

## Tasks

- **T1** [S1-S7] — ADR 0049 + this feature doc.
- **T2** [S1,S2,S4] — `infra/compose/prod.yaml` overlay (hardening + security env) and Makefile
  prod targets wired through the existing overlay mechanism.
- **T3** [S3] — `migrate` one-shot release job in the overlay + structural compose tests
  (RED→GREEN, skip when Docker is unavailable).
- **T4** [S4] — Production settings invariant in `app/settings/config.py` + tests (RED→GREEN).
- **T5** [S6] — `docs/deploy/release-checklist.md` (deploy, drills, rollback).
- **T6** [S5,S7] — Live rehearsal (prod deploy, failed migration, rollback), gates, marks,
  merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F9-03" — the plan's F9-03 (production deployment and release
  process). Scope chosen: "Esencial verificable (recomendado)" (tenth consecutive time): prod
  overlay, migration release job, fail-closed env validation, release checklist with rehearsed
  drills; image registry, CI/CD automation, and Kubernetes stay operator pendings.
