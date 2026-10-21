# Alert definitions (F9-02, ADR 0048 D6)

**Status:** Definitions before routing. No alert routing (email, chat, pager) is wired yet — that is an operator pending. Thresholds marked **provisional** exist so the conditions are reviewable; the plan's risk note applies: calibrate them against pilot evidence instead of trusting the first numbers.

**Signals available today:** `/api/metricsz` counters (process-local, reset on restart), structured events on the `rsvp.events` logger (`request_completed`, `job_progress`, `audit`), durable `audit_events` rows, and job rows (`status`, `attempts`, `last_error`). Trace any incident by filtering `rsvp.events` on `request_id` / `job_id`.

| # | Alert | Condition (provisional) | Severity | User impact | Runbook |
|---|---|---|---|---|---|
| A1 | Stuck jobs | Any job `queued` > 15 min, or `claimed`/`running` > 30 min, with no `job_progress` event | warning | Uploads/processing visibly delayed | [stuck-jobs.md](stuck-jobs.md) |
| A2 | Dead letters | Any job enters `dead` | warning | The work item failed permanently; user sees a failed outcome | [dead-letters.md](dead-letters.md) |
| A3 | Data inconsistency | Consistency checker reports missing/orphan objects, or DB/object reference mismatch | critical | Potential data loss or wrong content served | [data-inconsistency.md](data-inconsistency.md) |
| A4 | Provider failure | ≥ 3 job failures in 10 min whose `last_error`/audit reason indicates provider or gateway refusal (non-budget) | warning | Enrichment/NLP features degrade; reading still works (core is model-disabled-safe) | [provider-failure.md](provider-failure.md) |
| A5 | Cost spikes | ≥ 5 budget denials in 24 h, or daily gateway budget consumed > 80% before hour 12 | warning | AI features may refuse until the period resets | [cost-spikes.md](cost-spikes.md) |
| A6 | Deletion failure | Any deletion job reaches `failed`/`dead`, or a deletion audit event records failure | critical | Erasure promises at risk; privacy exposure | [deletion-failure.md](deletion-failure.md) |
| A7 | Server errors | `requests_5xx` > 5 in 10 min per process | warning | Intermittent failures on some surface | [data-inconsistency.md](data-inconsistency.md) (first triage) or the surface's own docs |
| A8 | Rate-limit pressure | `rate_limited_total` > 100/hour per process sustained | info | Legitimate users may see 429s if thresholds are too tight | threat-model T1/T8; tune `rate_limit_*` settings |

**Alert gaps (honest):** queue-age and storage-latency alerts need the shared metrics store (operator pending); the counters above are per-process. Consistency checking itself lands with F9-04 — until then A3 fires from manual checks only.
