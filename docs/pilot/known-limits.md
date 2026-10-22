# Known limits (F9-05, ADR 0051 D5)

Every number below comes from an executed run on **this host** (single 2 vCPU host, production
overlay, load-test overlay during measurement windows) and links the run that produced it. Scaling
to another environment means re-running `infra/loadgen/run_load.py` there — these numbers do not
transfer. Unknowns are listed as unknowns.

## Measured — load (fills after the F9-05 T6 runs)

- Reader hot path (`--scenario reader`): p50 / p95 / max, rps — _pending measurement_.
- E2E upload→ingest→read→delete (`--scenario e2e`): p50 / p95 / max, rps — _pending measurement_.
- Ingestion wait (request→`ready`, the queue latency a reader experiences): p50 / p95 / max —
  _pending measurement_.
- Large document (2 MB markdown, `--scenario large`): ingest wait, content fetch — _pending
  measurement_.
- Soak (bounded, `--interval` pacing): stability over the run, error rate — _pending measurement_.

## Measured — backpressure and failure behaviour

- **Rate limiter is real and per-IP**: machine-speed load from one IP was rejected with 429s
  (240 req/min default) while the service stayed healthy. Without the load-test overlay the
  generator measures the limiter, not the service. With `RATE_LIMIT_API_PER_MINUTE` raised for a
  window, the limiter path still engages. (F9-05 T2 smoke, loadtest overlay commit.)
- **Ingestion visibility order** (fixed in F9-05): the worker previously marked processing `ready`
  before committing the canonical version, so a concurrent reader could see `ready` and then a
  content 422 ("document has no canonical versions yet") until persistence landed; the window
  widened with document size (reproduced from ~49 paragraphs upward, gone after the fix —
  commit `0f7f012`, order contract pinned by test).
- **Deletion under concurrent load**: a deletion job attempt failed once with a
  `fk_document_versions_document_id` violation and succeeded on its scheduled retry (F9-05 T2
  load window, worker log). Eventual-consistency retry, no data left behind; recorded as a known
  behaviour to watch, not fixed.
- **Failure drills** (D1 Redis, D2 Garage, D3 worker): expected-vs-observed in
  `docs/pilot/failure-drills.md` — _filled by F9-05 T6_.

## Known unknowns (honest gaps)

- No ≥24h unattended soak yet — the bounded soak covers minutes; the long soak is an operator
  pending before widening the pilot.
- Single-host, single-process scaling: no evidence about multiple API replicas, external Postgres,
  or a registry-based deployment (operator pendings from ADR 0049).
- Alert gaps: queue-age and storage-latency alerts need a shared metrics store (F9-02 honest gap);
  today they are manual checks.
- Cost/budget posture is untested in the pilot because `MODEL_MODE=disabled` — A4/A5 alerts
  have no pilot-phase exercise.
