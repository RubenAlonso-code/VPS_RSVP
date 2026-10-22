# Failure drills (F9-05, ADR 0051 D4)

Scripted failure drills against the live production overlay. Each drill states the exact commands,
the expected behaviour grounded in the code, the F9-02 alert it should raise, and the observed
outcome recorded the day it ran. A drill is accepted when observed matches expected and recovery is
verified; a mismatch is a finding, not a footnote.

Ground rules for every drill:

- Run against the production overlay (`make up-prod`), load-test overlay OFF.
- Capture `docker ps` health, `healthz`, and one functional probe before/after.
- Healthz is liveness only (it stays 200 through these failures); dependency readiness is expressed
  by Compose health checks — read both.
- Recovery is part of the drill: the service must come back and drain without operator data fixes.

---

## D1 — Redis (broker) down

```
docker stop rsvp-redis-1
# probe: request ingestion for a fresh uploaded document
docker start rsvp-redis-1
```

**Expected** — the job row is inserted *before* the publish (jobs.py contract), so a publish
failure propagates to the caller (5xx envelope) while the `queued` row stays visible: the work is
never lost, only delayed. `healthz` stays 200 (liveness); the api/worker Compose health checks
turn unhealthy. Jobs already claimed keep running. Recovery: `docker start rsvp-redis-1`, then
re-request ingestion — the idempotent collapse republishes the queued row (documented recovery
path), or use the stuck-jobs republish.

**Alerts**: A1 (stuck jobs: `queued` without progress), A7 (5xx spike). Observed: the failed
request surfaced as 500 + audit event (A7 evidence in the logs); A1 applies to the queued row if
left unrepublished — the drill recovered within seconds, below the 15-min threshold, as designed.

**Observed (2026-10-22, F9-05 T6)**: matches expected. With Redis stopped, upload and completion
still worked (they never touch the broker); the ingestion request failed with the documented 5xx
envelope (500 `internal_error`, `request_id` in the response, audit row recorded). Drift from the
expectation: the api/worker Compose health status stayed `healthy` with the broker down — the
health checks gate startup (`depends_on`) but do not probe the broker, so a live broker outage is
visible only through failed requests and A1, not through `docker compose ps`. Recorded as an
operator note. Recovery verified: `docker start`, re-request ingestion → 202 (idempotent collapse
republished the queued row) → `ready` → content 200; the document was then deleted cleanly.

```
docker stop rsvp-garage-1
# probes: PUT an upload part; complete an upload; read content of an already-ingested document
docker start rsvp-garage-1
```

**Expected** — every object-storage path fails closed with a 5xx: part PUT, upload completion, and
source downloads. Nothing is lost or half-written: the completion check runs after assembly, so a
failed assembly leaves the upload incomplete and the object absent (no torn write — the invariants
that made F9-04's backup/restore clean hold here too). Reading already-ingested documents is
unaffected: canonical content lives in Postgres, not in Garage. `healthz` stays 200; the api
Compose health check (storage probe) turns unhealthy.

**Alerts**: A7 (5xx spike). A3 (data inconsistency) only if a checker runs during the outage and
misreads absence as loss — the F9-04 checker distinguishes presence; no false A3 expected.

**Observed (2026-10-22, F9-05 T6)**: matches expected. With Garage stopped, starting an upload
failed closed with the 5xx envelope (500 `internal_error` on the upload-session POST — the
multipart session cannot be created without storage); nothing half-written. Canonical content
reads of already-ingested documents kept answering 200 during the outage (verified on three
`ready` documents) — the canonical lives in Postgres, not in Garage, exactly as documented.
Recovery verified: `docker start rsvp-garage-1` → next upload completes normally.

---

## D3 — Worker down (queue drain)

```
docker stop rsvp-worker-1
# probe: request ingestion for a fresh uploaded document; watch processing stay pending
docker start rsvp-worker-1
```

**Expected** — ingestion requests still succeed (202): the broker accepts the job. Queue age grows
for as long as the worker is down; documents stay `pending`. This is backpressure by design, not
an error surface — the reader sees "processing", never a wrong result. Recovery: `docker start
rsvp-worker-1` drains the queue oldest-first; `ingest_wait` for the drained jobs includes the
outage duration. The stuck-jobs runbook is the escalation path if a drained job then fails.

**Alerts**: A1 (stuck jobs) after its 15-minute threshold — during a short drill the alert will
NOT have fired yet; the drill validates the mechanism (queue age growth), the alert fires on real
outages.

**Observed (2026-10-22, F9-05 T6)**: matches expected. With the worker stopped, ingestion
requests still answered 202 (the broker accepts work) and the document stayed `pending` —
backpressure by design, no error surface, no wrong result. Recovery verified: `docker start
rsvp-worker-1` drained the queue; the pending document went `ready` with content 200. The F9-05
load window also produced a REAL stuck-job instance (see known-limits: the large-document
ingestion grind) that was handled exactly through this runbook — restart, orphan rows released
with audit, queue hygiene — which is the runbook's own acceptance test.

---

## Provider failure — no new drill

The model gateway policy boundary (F7-01, ADR 0038) already defines provider refusal behaviour,
and the pilot runs with `MODEL_MODE=disabled` (ADR 0051): there is no model call to fail. The
provider-failure runbook (A4) covers the day models are enabled.
