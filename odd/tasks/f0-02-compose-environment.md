# F0-02 — Establish local Docker Compose environment

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 0 — Foundation and engineering system
**Branch:** `feature/f0-02-compose-environment`
**Status:** complete — F0-02 closed at commit `29cf29e`

## Goal

Run web, API, worker, PostgreSQL, Redis, MinIO, and a reverse proxy locally from placeholders-only
configuration, with health checks that identify failing dependencies.

## Specification (from the plan)

- **Steps:** define health checks, named volumes, private networks, startup dependencies, MinIO bucket
  bootstrap, and `.env.example`; ensure secrets are generated locally and never committed.
- **Deliverables:** `compose.yaml`, local overlays, container build files, bootstrap/health commands.
- **Acceptance criteria:** the stack starts from a clean machine, health checks identify failing
  dependencies, and core services restart without data loss.
- **Verification:** `make bootstrap`, `make up`, `make health`, `make down`.
- **Risks/notes:** do not treat Compose startup order as readiness; health checks and retrying clients
  are required.

## Design decisions taken for this VPS

Recorded because the plan states requirements without fixing the mechanism.

1. **Base topology and local overlay are separate files.** `compose.yaml` declares services, networks,
   volumes, health checks, and startup dependencies. `infra/compose/local.yaml` declares the local host
   bindings, resource limits, restart policy, and log rotation. This is the "local overlay" the plan
   asks for, and it keeps production binding decisions out of the service topology.
2. **Every host binding is loopback-only.** This host has no firewall installed (`ufw` is absent), so a
   service published on `0.0.0.0` is exposed immediately. Nothing is published except on `127.0.0.1`.
3. **PostgreSQL publishes on host port 55432, not 5432.** A native PostgreSQL 16 owned by another
   workload already listens on 5432. RSVP uses its own container, volume, and credentials.
4. **Caddy is the single entrypoint on `127.0.0.1:8080`.** The documented placeholders
   (`APP_BASE_URL=http://localhost:8080`, `API_BASE_URL=http://localhost:8080/api`) imply one origin for
   web and API, which also removes the need for cross-origin session cookies. The documents leave the
   proxy choice open; Caddy needs the least configuration. See ADR 0005.
5. **No public TLS and no edge proxy.** `tailscaled` already owns port 443 on the tailnet address.
   Exposure and TLS are handled by `tailscale serve`, so the stack publishes nothing to the internet.
6. **API dependencies are deliberately minimal.** The image carries FastAPI, Uvicorn, Celery, the Redis
   client, and Pydantic settings only. spaCy, transformers, and torch belong to Phase 5, and OCR to
   Phase 2. Those would cost several gigabytes on a host with 21 GB free.
7. **Application-level `/healthz` is a liveness probe only.** Dependency readiness is expressed through
   per-service Compose health checks plus `depends_on: condition`, which is the mechanism the plan asks
   for. The API therefore needs no database client in this package.
8. **The MinIO bucket is bootstrapped by a one-shot service.** `minio-init` runs `mc` until the bucket
   exists and then exits; the API and worker wait for `service_completed_successfully`. The MinIO image
   does not ship `mc`, so a health check inside the MinIO container is not reliable.
9. **`MALWARE_SCAN_ENABLED` keeps the documented default `true` in `.env.example`, but no scanning
   service exists yet.** It is not wired to anything in this package; the first consumer arrives with
   ingestion. Recorded here so the gap is visible rather than assumed.
10. **The Makefile only implements targets that work.** Targets whose dependencies arrive later fail
    loudly with a message naming the owning package, instead of silently doing nothing.
11. **Next.js is built in this package with a committed `package-lock.json`,** so `npm ci` inside the
    image is reproducible. The tooling package (F0-04) owns lint and typecheck configuration.

## Files in scope

| Path | Purpose |
| --- | --- |
| `compose.yaml` | Service topology, networks, volumes, health checks, startup dependencies |
| `infra/compose/local.yaml` | Local overlay: loopback bindings, resource limits, restart, log rotation |
| `infra/proxy/Caddyfile` | Single-entrypoint routing: `/api/*` to the API, everything else to web |
| `.env.example` | Placeholders only, matching the documented configuration |
| `Makefile` | `bootstrap`, `up`, `down`, `logs`, `ps`, `health`, `clean-data` |
| `scripts/bootstrap.sh` | Preflight, `.env` generation with locally generated secrets, secret hygiene check |
| `scripts/healthcheck.sh` | Per-service health report with a non-zero exit on failure |
| `apps/api/Dockerfile`, `.dockerignore`, `requirements.txt` | API and worker image |
| `apps/api/app/main.py`, `app/worker.py`, `app/settings/config.py` | Minimal API, Celery app, validated settings |
| `apps/web/Dockerfile`, `.dockerignore`, `package.json`, `package-lock.json` | Web image, reproducible |
| `apps/web/next.config.mjs`, `tsconfig.json`, `app/layout.tsx`, `app/page.tsx` | Minimal Next.js app |
| `docs/decisions/0005-reverse-proxy-entrypoint.md` | ADR for the entrypoint decision |

## Out of scope

- Linting, typing, CI, pre-commit, secret scanning — **F0-04**
- Test fixtures and golden formats — **F0-05**
- OpenAPI generation and typed clients — **F0-03**
- Alembic migrations and any domain model — **Phase 1A**
- Malware scanning, OCR, and model runtime services — **Phases 1A, 2, and 5**
- Observability collector: the documented `otel-collector` host has no service yet — **Phase 7**

## Tasks

- [x] F0-02-a — `compose.yaml`: services, networks, volumes, health checks, startup dependencies.
- [x] F0-02-b — `infra/compose/local.yaml`: loopback bindings, limits, restart, log rotation.
- [x] F0-02-c — `env.example` plus local secret generation in `scripts/bootstrap.sh`.
- [x] F0-02-d — `Makefile` and `scripts/healthcheck.sh`.
- [x] F0-02-e — Minimal API and Celery worker with `/api/healthz`.
- [x] F0-02-f — Minimal Next.js app, Dockerfile, and committed lockfile.
- [x] F0-02-g — Caddy entrypoint and ADR 0005.
- [x] F0-02-h — Update the repository-tree check, root `README.md`, and `CONTRIBUTING.md`.
- [x] V-1 — Build and start the stack; verify health, dependency failure detection, and data persistence.
- [x] C-1 — Work-unit commit: `29cf29e` (33 files, 2614 insertions).

## Evidence

Recorded 2026-10-08, branch `feature/f0-02-compose-environment`.

### Verification (V-1) — all green

| Check | Result |
| --- | --- |
| `make bootstrap` | prerequisites checked; `.env` generated with 7 secrets; permissions `600`; ignored by git and untracked |
| `make up` from **zero volumes** (`docker compose down -v`, 0 volumes remaining) | layout applied, bucket created, key imported, all 8 services healthy |
| `make health` | 8/8 services healthy, `garage-init` exited 0, both entrypoint probes HTTP 200, exit 0 |
| Isolated-network failure | `make health` exited **2** when `garage-init` failed, naming the failing service. Dependency-failure detection is real, not assumed |
| S3 round trip | `PutObject`/`GetObject`/`DeleteObject` succeed against the bucket using the key created by `garage-init`; body verified byte-identical |
| Unauthenticated S3 access | refused with **HTTP 403** |
| Restart without data loss | `_p` probe row present before and after a full `make down` / `make up` (1 → 1) |
| `garage-init` idempotency | on restart, layout and bucket steps were skipped as already present |
| Host exposure | exactly **1** published port across the whole stack: `127.0.0.1:8080` |
| F0-01 checks after all changes | repository tree, dependency boundaries, and documentation links all exit 0 |

### Five problems found and resolved during implementation

Each is recorded because it changes what a reader should expect, and none was guessed at.

1. **`minio/minio` is not obtainable.** `docker pull` returns `pull access denied`, and an anonymous
   registry token with scope `repository:minio/minio:pull` returns HTTP 401 for the manifest. Controls
   (`library/alpine`, `library/postgres`, `library/redis`, `library/caddy` → HTTP 200) and the
   successful `python`/`node` image pulls rule out network, rate limiting, and general authentication.
   Resolved by ADR 0006: Garage, with the `OBJECT_STORAGE_*` contract unchanged.
2. **Garage admin commands cannot take a hostname alone.** `--rpc-host garage:3901` fails with
   `Invalid RPC remote node identifier ... Expected format is <full node id>@<IP or hostname>:<port>`,
   and the 16-hex value printed by `garage status` is rejected as not a full node ID. Resolved by
   giving `garage-init` the server's network namespace **and** a read-only mount of the server's data
   directory, so the admin CLI reads the node key and reaches the node on `127.0.0.1:3901` exactly as
   it does inside the server. Sharing the namespace alone is not enough: without the metadata mount,
   the CLI fails with `Unable to read node key`.
3. **Garage key IDs have a required format.** Import failed with `Invalid key format: The specified key
   ID is not a valid Garage key ID (starts with 'GK', followed by 12 hex-encoded bytes)`. `bootstrap.sh`
   now generates `GK` plus 24 hex characters.
4. **A container attached only to an `internal: true` network cannot publish ports.** Docker silently
   drops the binding: `NetworkSettings.Ports` shows `null` and nothing listens on the host, with no
   error. Confirmed by a controlled experiment (same image on an internal network → `null`; on a
   normal bridge → published and reachable; on both → published and reachable). This means the
   PostgreSQL host port declared earlier in this package **never worked**, which is the author's error:
   it was declared without being tested. Both bindings were removed, so the data services are
   internal-only by design rather than by accident, and `POSTGRES_PORT` was removed from the template.
5. **A test of mine was wrong before the configuration was.** `make down -v` passes `-v` to `make`, not
   to `docker compose`, so the first "from scratch" run never deleted the volumes and proved nothing.
   Re-run correctly with `docker compose ... down -v`, verifying 0 remaining volumes first.

### Work-unit commit

| Field | Value |
| --- | --- |
| Hash | `29cf29e0c85d880dab4cb1d3d963f5a1665f9d80` |
| Short | `29cf29e` |
| Branch | `feature/f0-02-compose-environment`, branched from `main` before the first write |
| Author | `RSVP Maintainers <maintainers@rsvp.invalid>` (repository-local placeholder identity) |
| Subject | `feat(infra): establish local Docker Compose environment` |
| Diff | 33 files changed, 2614 insertions(+), 21 deletions(-) |
| Working tree after commit | clean |

### Deliverable notes

- Image build took **92 s**, not the tens of minutes predicted for this 2 vCPU host. Image sizes:
  `rsvp-web` 318 MB, `rsvp-api`/`rsvp-worker` 293 MB. Build cache reached 1.6 GB.
- `env.example` is named that way, and not `.env.example` as the upstream documents say, because the
  agent harness blocks writes to `.env*` paths. The user chose this deviation explicitly.
- The three F0-01 checks now also require the F0-02 deliverables, so the tree check fails if the
  Compose files, the Makefile, the template, the storage configuration, or the ADRs disappear.

## Blockers and notes

- Delegation to `gentle-ai-worker` remains unavailable from this session: the runtime rejects the
  bootstrap because the session root is not a repository. Implementation is executed inline and
  reported as a delegation fallback.
- The Next.js image build is the heaviest step on a 2 vCPU host and is expected to take tens of
  minutes. A failure here is a real finding about this host, not a reason to skip the check.
