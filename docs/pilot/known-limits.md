# Known limits (F9-05, ADR 0051 D5)

Every number below comes from an executed run on **this host** (single 2 vCPU host, production
overlay, load-test overlay during measurement windows) and links the run that produced it. Scaling
to another environment means re-running `infra/loadgen/run_load.py` there — these numbers do not
transfer. Unknowns are listed as unknowns.

## Measured — load (2026-10-22, F9-05 T6; production overlay, load-test window where noted)

- Reader hot path (`--scenario reader`, 3 users, 60 s): **5,585 requests, 0 errors**, p50
  **30.9 ms**, p95 **47.7 ms**, max 170.5 ms, **93 rps**. API container peaked at ~84% CPU and
  119 MiB / 768 MiB; Postgres idle ~23% CPU. Single 2 vCPU host.
- E2E upload→ingest→read→delete (`--scenario e2e`, 2 users, 60 s): **870 requests, 0 errors**,
  p50 27.5 ms, p95 **75.1 ms**, max 874.2 ms, 14.5 rps. Ingestion wait (request→`ready` — the
  queue latency a reader experiences, ~8k-char documents): p50 **1.54 s**, p95 **2.29 s**, max
  2.52 s. Worker saturated at ~100% CPU during ingestion bursts; Postgres ~42%.
- Large document, live E2E at **300 KB**: ingest wait **12.5 s** → `ready` → content 200.
- Extraction cost scales linearly at roughly **14 s/MB** on this host (measured standalone:
  100 KB → 1.4 s, 300 KB → 3.9 s, 500 KB → 6.9 s), dominated by the provenance-tracking
  normalizer (see the known defect below); a 2 MB document's full ingestion exceeded **8 minutes**
  on the busy host.
- Soak (bounded, 10 min, 1 user at gentle 2 s pacing, default rate limits): **1,169 requests,
  0 errors**, p50 14.4 ms, p95 21.4 ms, max 160.7 ms. (The first 10-minute soak run was discarded
  as invalid — the generator had picked a drill-leftover document with no canonical content and
  recorded one content 422 per iteration; re-run clean on a `ready` document. The discarded run's
  989 other requests were error-free.)

## Measured — document-size limit (pilot cap)

- **Pilot cap: uploads up to ~300 KB** (measured: ingest wait 12.5 s end-to-end, clean content).
  Larger documents WORK but are slow (see 2 MB case): extraction alone is ~14 s/MB, and the
  persistence of very large token sets adds minutes on this host.
- **Known defect found by this validation (follow-up, own package):** the provenance-tracking
  normalizer (`app/domain/normalization.py`) rebuilds its character buffer once per transform per
  character — profiling a 2 MB extract showed **24.9 M `append` calls and ~63 s cumulative** in
  `normalize` under the profiler. The result is correct (provenance contracts intact) but the
  constant per character is brutal. Optimization requires care in byte-exact provenance code; it
  is deliberately NOT rushed into this validation package.
- **Operational incident from the 2 MB case (handled, recorded as evidence):** the worker's
  `ingest` fork ground for >8 min holding an open transaction; a concurrent deletion of the same
  document blocked on its lock and consumed both worker slots (queue stall). Recovered exactly per
  `stuck-jobs.md`: worker restart, orphan `running` rows released to `cancelled` with audit rows,
  zombie rows from pre-pilot development (Oct 13/18) cancelled, stranded tombstone cleaned. The
  incident validates the runbook; the defect feeds the follow-up above.

## Measured — backpressure and failure behaviour

- **Rate limiter is real and per-IP**: machine-speed load from one IP was rejected with 429s
  (240 req/min default) while the service stayed healthy. Without the load-test overlay the
  generator measures the limiter, not the service. With `RATE_LIMIT_API_PER_MINUTE` raised for a
  window, the limiter path still engages. (F9-05 T2 smoke + T6 runs; overlay is a committed,
  documented window tool.)
- **Failure drills (D1 Redis, D2 Garage, D3 worker)**: all three matched expectations; observed
  outcomes and one drift note (compose health checks do not probe the broker) are recorded in
  `docs/pilot/failure-drills.md`. Rollback rehearsal re-run both directions (release checklist,
  2026-10-22).

## Known unknowns (honest gaps)

- No ≥24h unattended soak yet — this package ran a bounded 10-minute soak; the long soak is an
  operator pending before widening the pilot.
- Single-host, single-process scaling: no evidence about multiple API replicas, external Postgres,
  or a registry-based deployment (operator pendings from ADR 0049).
- Alert gaps: queue-age and storage-latency alerts need a shared metrics store (F9-02 honest gap);
  today they are manual checks. Compose health checks do not probe the broker (D1 drift note).
- Cost/budget posture is untested in the pilot because `MODEL_MODE=disabled` — A4/A5 alerts
  have no pilot-phase exercise.
- The deletion-under-load retry behaviour seen in the F9-05 load window (FK violation on
  `document_versions`, succeeded on scheduled retry) is recorded as a behaviour to watch, not
  fixed.
