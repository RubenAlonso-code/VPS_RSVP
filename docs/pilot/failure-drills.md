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

**Alerts**: A1 (stuck jobs: `queued` without progress), A7 (5xx spike).

**Observed (2026-10-22, F9-05 T6)**: — pending —

---

## D2 — Garage (object storage) down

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

**Observed (2026-10-22, F9-05 T6)**: — pending —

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

**Observed (2026-10-22, F9-05 T6)**: — pending —

---

## Provider failure — no new drill

The model gateway policy boundary (F7-01, ADR 0038) already defines provider refusal behaviour,
and the pilot runs with `MODEL_MODE=disabled` (ADR 0051): there is no model call to fail. The
provider-failure runbook (A4) covers the day models are enabled.
