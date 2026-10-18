# ADR 0028 — Calibration sessions and profiles (F5-01)

## Context

VS1 delivered reading without any speed guidance: the user picks a WPM and keeps it. VS3 needs a
measured starting point. The plan is explicit about what calibration must NOT be: it estimates a
**useful speed range by language and domain**, not a permanent maximum WPM, and it is product
guidance — never diagnosis or a scientifically validated assessment.

The existing reading stack (ADR for F3-04) already established the patterns this package reuses:
client-driven sessions, closed vocabularies validated at the edge, versioned derivations
(`computation_version`), and honest empties instead of invented numbers. Calibration follows the
same discipline, but it is a **server-driven protocol** (the client cannot be trusted to define the
measurement), so the state machine lives on the server and the client walks it trial by trial.

## Decisions

### D1 — Calibration is its own bounded domain

`app/domain/calibration.py` owns the protocol vocabulary, the state machine, and the profile shape.
Nothing in `domain/reading.py` changes. A calibration run is keyed by `(tenant, user, language,
domain)` and is **single-active**: starting a new run abandons any in-progress one for the same
scope. The language is BCP-47 (shape-validated like ADR 0026's correction language); the domain is a
short free-form label (`general` by default) — it partitions guidance, it does not model expertise.

### D2 — Protocol v1 (`POLICY_VERSION = "calibration-v1"`)

A run consists of one trial per speed from the fixed ladder `SPEEDS = (250, 400, 600, 850)` WPM.
The **order is counterbalanced by a seeded PRNG**: `random.Random(seed)` shuffles the speed list
once at run creation, the seed is stored on the run, and the same seed always reproduces the same
order (verified by test). The synthetic passage set (short, deterministic fixtures shipped in
`domain/calibration_passages.py`, one per language entry point with an English fallback) provides
the reading material; passages are platform content, not user documents, and need no storage row.

Each trial record collects the raw signals: target WPM, measured effective WPM, comprehension
(0–100), confidence (0–100), effort (1–5), fatigue (1–5). All raw values are stored; v1 derives the
recommendation from comprehension only and leaves the rest visible for F5-04's aggregates.

### D3 — The recommendation is a range with recorded uncertainty, or an honest refusal

`derive_profile` (pure function, unit-tested) scans the completed trials and marks a speed **usable**
when its comprehension is at or above `COMPREHENSION_FLOOR = 70`. The recommended range is
`[min(usable), max(usable)]`. When fewer than `MIN_USABLE_TRIALS = 2` speeds are usable, the profile
is created with `status = insufficient` and **no range** — the UI must show the raw trials instead
of a fabricated number. The profile records its evidence: `trials_count`, `usable_count`,
`first_trial_at`, `last_trial_at`, and `policy_version`.

### D4 — Protocol state machine

Run states: `in_progress → completed | abandoned`. Trial submission requires `in_progress`, the
exact `trial_index` within range, and one trial per index (a duplicate index is a client error, not
a silent overwrite). `complete` requires every trial recorded. `abandon` is allowed at any point of
an in-progress run and produces no profile — abandoned and incomplete calibration is a normal,
honest outcome. Skipping (D5) and resetting are profile operations, not run states.

### D5 — Skip, staleness, and reset

- **Skip**: `POST /profile/skip` writes a profile with `status = skipped` and no evidence — the
  user declines calibration; the UI must respect that without nagging.
- **Staleness**: `STALE_AFTER_DAYS = 90`. `get_profile` computes staleness on read from
  `last_trial_at` (a profile with no evidence, i.e. skipped, is never stale); a stale active profile
  is reported as `status = stale`, which is the recalibration trigger. No background job exists in
  v1 — the trigger is visible state, not a scheduler.
- **Reset**: `DELETE /profile` removes the profile (and its run history) for that language/domain.
  Fixed/manual speed controls (VS1) remain untouched by all of this: calibration is advisory input,
  never a gate.

### D6 — Persistence and API

Migration `0010_calibration.py` adds `calibration_runs`, `calibration_trials`, and
`calibration_profiles` (tenant-scoped, like every other table). The repository port lives in
`application/ports.py` with an in-memory fake for tests and a SQL adapter, following the canonical
repository pattern. API under `/api/v1/calibration`:

- `POST /runs` — start (or restart, abandoning any active run) for `{language, domain?}`.
- `GET /runs/{run_id}` — run with its assigned trial order and recorded trials.
- `POST /runs/{run_id}/trials` — submit one trial result.
- `POST /runs/{run_id}/complete` — finish and derive the profile.
- `POST /runs/{run_id}/abandon` — abandon.
- `GET /profile?language=&domain=` — profile or 404 (honest empty).
- `POST /profile/skip`, `DELETE /profile` — D5 operations.
- `GET /passages?language=` — the synthetic passage set for the client to render.

Ownership is per user (not per document): the actor reads and writes only their own calibration
data, and every denied attempt is audited like the other services.

## Consequences

- The deliverable "Calibration API/UI" ships the API contract in this package; the UI wiring is
  follow-up work tracked in the plan, as with the ingestion packages.
- Delayed rechecks are modeled only as read-time staleness; scheduled recheck campaigns are future
  work and must not silently overwrite a profile the user has not asked to refresh.
- The protocol is versioned end to end (`policy_version` on runs and profiles): changing speeds,
  floor, or derivation produces a new version and consumers can see which rules produced a number.
