# ADR 0051: Pilot readiness validation and the pilot's feature set

Date: 2026-10-22
Status: Accepted (F9-05)
Related: 0013 (queue isolation), 0046 (rate limiting), 0048 (observability), 0049 (production
overlay), 0050 (backups), F7-01 (model gateway), F9-02 alerts, F9-03 rollback, F9-04 drills

## Context

F9-05 is the plan's final gate before a controlled pilot: representative workloads, backpressure,
failure recovery, and operational ownership — with the plan's own constraint that benchmark numbers
come from executed tests in the target environment, never from the plan. The production overlay is
live (ADR 0049), backups and restore are rehearsed (ADR 0050), and the observability baseline ships
metrics and alerts (ADR 0048).

Two product decisions are recorded here:

- **The pilot feature set is core reading only**: upload (all formats already adversarially
  tested), traditional and RSVP reading, progress, and offline downloads. `MODEL_MODE=disabled` —
  no enrichment, no AI features, no flashcards/training UI in the pilot. Everything else stays
  built but disabled; enabling it is a later, separately gated decision.
- **Scope of this package** is the essential-verifiable set (twelfth consecutive choice): a
  zero-dependency load generator, bounded soak, scripted failure drills, a repeated rollback, known
  limits, the pilot runbook with a support/escalation matrix, and a go/no-go record whose unmet
  criteria are named, not hidden.

## Decisions

### D1 — The load generator is a repository script over existing dependencies

`infra/loadgen/` uses asyncio + httpx (already in the dependency tree) against the **live stack on
this host** — the target environment itself. No k6/Locust dependency: the generator must be
reviewable, reproducible from the repo, and honest about what it measures (client-side latency
through the real proxy, not in-process fixtures).

### D2 — Scenarios model exactly the pilot feature set

Three scenarios: (1) end-to-end upload → ingest job → content fetch → delete (exercises the queue,
storage, and the deletion path under load, and cleans up after itself); (2) mixed reader API load
(login, library, content ranges, reading progress) — the hot path a real reader session generates;
(3) one large-document pass (multi-megabyte text through ingestion). Reporting is p50/p95/max
latency, error counts, and job queue age; results land in the known-limits doc verbatim from the
run, never hand-adjusted.

### D3 — Soak is the same generator with a duration parameter

A bounded soak (minutes, not hours) runs in this package; a ≥24h unattended soak before opening the
pilot wider is an operator pending. The generator is one binary behaviour — load and soak differ
only in duration and report cadence.

### D4 — Failure drills are scripted, with expected-vs-observed recorded

Each drill (Redis down, Garage down, worker down) has the exact commands, the expected behaviour
from the architecture (fail-closed upload paths, queue age growth, recovery on restart), and a
recorded observed outcome. Each drill names the F9-02 alert that should fire — this is where alert
definitions meet reality. Provider failure needs no new drill: the gateway policy boundary (F7-01)
already handles it and MODEL_MODE is disabled in the pilot.

### D5 — Known limits are evidence-linked or absent

`docs/pilot/known-limits.md` states capacity findings (throughput, p95 under the tested load, queue
behaviour, resource headroom from `docker stats`) with a link to the run that produced each number.
Nothing is stated from intuition. Unknowns are listed as unknowns.

### D6 — The go/no-go record is a checklist with evidence, and it may say "not yet"

`docs/pilot/go-no-go.md` walks the plan's pilot exit criteria; each line cites its evidence
(ADR/test/drill) or names what is missing. The accessibility recorded manual evaluation and any
unmet item keep the record at "conditional" — the honest state — with the named condition. The
pilot runbook and support/escalation matrix complete the operator story.

## Consequences

- The pilot starts (when the record says go) with a narrow, well-tested feature set and known
  limits; widening the feature set re-runs the relevant gates rather than assuming them.
- Load numbers are valid for this 2 vCPU host only — scaling to another environment means re-running
  the generator there.
- The generator joins the operator toolkit: re-running it after infrastructure changes is cheap.
