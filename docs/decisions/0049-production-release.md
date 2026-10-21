# ADR 0049: Production deployment and release process

Date: 2026-10-19
Status: Accepted (F9-03)
Related: 0001 (layering), 0006 (object storage), 0013 (queue isolation), F0-02 (compose stack),
F9-01 (security hardening), F9-02 (observability baseline)

## Context

F9-03 closes the deployment story of the plan: the same artifacts that pass `make ci` must reach a
running stack through controlled migrations and a reversible release. The topology already exists
(F0-02): `compose.yaml` declares services, networks, volumes and health checks; `infra/compose/local.yaml`
is a local overlay (loopback-only publishing, resource limits, restart policy, log rotation); images are
built from source (`apps/api/Dockerfile` non-root uid 10001; `apps/web/Dockerfile`); the Makefile composes
overlays via `COMPOSE_FILES` with `COMPOSE_EXTRA_FILES` as the documented extension point.

Gaps against the plan's F9-03 steps: there is no production overlay (images run with default
capabilities and writable root filesystems); database migrations are applied by hand
(`make migrate` inside a running container) instead of a release job; nothing fails closed when a
production environment is misconfigured (`session_cookie_secure` defaults to `false` so local plain-HTTP
development works); and there is no written release checklist or rollback procedure. Kubernetes stays
optional per the plan and is not adopted: this host is a single-node pilot with no operator team.

## Decisions

### D1 — Production is a compose overlay on the same topology

`infra/compose/prod.yaml` carries only the production deltas (hardening, security-relevant
environment, the migration job) and is applied on top of `compose.yaml` — the same overlay pattern as
`local.yaml`. Local and production run the same images and the same topology; the overlays differ in
hardening and exposure, not in structure. No Kubernetes, no additional orchestrator (plan's own note:
do not adopt without operational need and ownership).

### D2 — Image hardening lives in the overlay, sized honestly per service

App-facing services (api, worker, web, proxy) run with `cap_drop: ALL` + `security_opt:
no-new-privileges` and a read-only root filesystem with `tmpfs` for `/tmp`, because none of them needs
to write below their declared volumes. Data services (postgres, redis, garage) get
`no-new-privileges` but keep their default capabilities and writable rootfs: their entrypoints need
them (postgres initialises its data directory at first boot), the data directories are volumes
anyway, and an overlay that lies about this would break first boot. The overlay comments name this
per service.

### D3 — Migrations run once per release as a one-shot job that gates the app

The production overlay adds a `migrate` service: the same api image, command `alembic upgrade head`,
`restart: "no"`, wired exactly like `garage-init` — `api` and `worker` depend on it with
`condition: service_completed_successfully`. `alembic upgrade head` is idempotent, so "runs once under
control" means: exactly one place runs it, before any app process starts, and a failed migration
leaves the app down (not half-up) with the failure in `docker compose logs migrate`. Migrations
remain forward-only in deployment; the additive-migrations policy (ADR 0002 lineage) is what makes
app rollback without DB downgrade safe.

### D4 — Production configuration fails closed at startup

`Settings` gains a production invariant: when `app_env == "production"`, a `session_cookie_secure`
of `false` refuses to start. The default stays `false` so local development and the test suite keep
working; the invariant is a loud refusal, not a silent override — a misconfigured production
environment must not boot. The production overlay sets `SESSION_COOKIE_SECURE: true` explicitly.

### D5 — Secrets stay out of images, verified by the existing gates

Secrets are injected at runtime from `.env` (created by `make bootstrap`, placeholders only in git);
images contain code and dependencies only. This was already true; F9-03 makes it an explicit,
verified property: the `make secrets` gate scans history, the Dockerfiles reference no `.env`, and
the release rehearsal re-verifies it on the built images. Nothing new is trusted without a check.

### D6 — The release process is a checklist with rehearsed failure paths

`docs/deploy/release-checklist.md` is a behaviour document: build images tagged with the release's
git sha, run the gates, deploy with the prod overlay, verify health and observability endpoints, and
— on failure — roll back by retagging the previous sha and redeploying (the database stays: forward-only
migrations keep older app versions compatible). Two drills are part of acceptance, not optional:
a failed-migration rehearsal (app must stay down and visible) and a prior-version rollback rehearsal.

## Consequences

- One topology, two overlays: production drift is a reviewed diff against `local.yaml`, not a fork.
- The manual `make migrate` path stays for local development; production deploys get the controlled
  one-shot path. Both run the same migrations.
- Read-only root filesystems will surface any hidden write dependency the first time production
  boots; the overlay is where that gets fixed, not the Dockerfiles.
- No image registry yet: rollback is retag-and-redeploy on the host by git sha. A registry and
  unattended CI/CD remain operator pendings for the pilot phase.
- The startup invariant is deliberately minimal (cookie security). Broader environment validation
  (TLS termination assumptions, model gateway budgets in production) is documented as pending until
  the pilot defines real production values.
