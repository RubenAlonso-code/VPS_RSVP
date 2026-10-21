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

- **T1** [S1-S7] — ADR 0049 + this feature doc. ✅ `77c3610`
- **T2** [S1,S2,S4] — `infra/compose/prod.yaml` (per-service hardening with commented exceptions,
  forced `APP_ENV=production` / `SESSION_COOKIE_SECURE=true`) + `make up-prod` / `down-prod`;
  resolved config verified. ✅ `5e0f98f`
- **T3** [S3] — `migrate` one-shot release job (same api image, gates api/worker) + 7 structural
  compose tests; RED demonstrated by removing the service; test fails loudly on a broken overlay
  instead of skipping. ✅ `54fa935`
- **T4** [S4] — Fail-closed production invariant in `Settings` (production + insecure cookie
  refuses to start); RED observed, 3/3 green, ruff + mypy clean. ✅ `c8660a9`
- **T5** [S6] — `docs/deploy/release-checklist.md`; 62 relative links verified by `make checks`.
  ✅ `c9892eb`
- **T6** [S5,S7] — Live rehearsal: prod deploy healthy after the caddy capability fix
  (`aa32f6f`); failed-migration drill (migrate exited 1, api never started, healthz 502);
  rollback drill exposed and fixed the rebuild-on-rollback flaw (`5657669`); round trip healthy.
  Contract regeneration for the F9-02 metricsz endpoint (additive). Gates green. Marks, merge,
  push, memory.

## Log

- **L1** (2026-10-19) — User: "F9-03" — the plan's F9-03 (production deployment and release
  process). Scope chosen: "Esencial verificable (recomendado)" (tenth consecutive time): prod
  overlay, migration release job, fail-closed env validation, release checklist with rehearsed
  drills; image registry, CI/CD automation, and Kubernetes stay operator pendings.
- **L2** (2026-10-19) — Rehearsal findings, all fixed and committed: (1) caddy's cap_net_bind_service
  is a FILE capability — with `cap_drop: ALL` exec fails (`operation not permitted`); the overlay
  gives NET_BIND_SERVICE back as the proxy's only added capability, pinned by a structural test.
  (2) Rollback by retag requires `--no-build`: `make up-prod` rebuilds from the working tree and
  would overwrite the previous image; `make up-prod-no-build` added, checklist corrected.
  (3) The compose structural test originally skipped on an unresolvable overlay — now a loud
  failure. (4) `contracts-check` exposed that the F9-02 metricsz endpoint never reached the
  golden contract; regenerated additively (36 insertions, 0 removals). Drill evidence: failed
  migration → `migrate` exited 1, api never started, healthz 502 (down, not half-up); rollback
  and restore round trip healthy (healthz and metricsz 200).
