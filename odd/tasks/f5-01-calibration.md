# F5-01 — Calibration sessions and profiles

Phase 3 (VS3) package 1: estimate a useful speed range by language/domain from a server-driven,
counterbalanced protocol. ADR: `docs/decisions/0028-calibration-sessions-profiles.md`.

## Specs

- **S1** — "Estimate a useful speed range by language/domain, not a permanent maximum WPM." The
  derivation (`derive_profile`) marks a speed usable at `COMPREHENSION_FLOOR = 70` comprehension,
  recommends `[min(usable), max(usable)]`, and with fewer than 2 usable speeds produces an
  `insufficient` profile with **no range** — never a fabricated number.
- **S2** — "Randomized/counterbalanced speed order" that is reproducible: the run stores a seed; the
  same seed shuffles the fixed ladder `(250, 400, 600, 850)` into the same order (seeded PRNG test).
- **S3** — "Comprehension/confidence/effort/fatigue collection": every trial stores target WPM,
  effective WPM, comprehension (0–100), confidence (0–100), effort (1–5), fatigue (1–5); all raw
  values are kept, v1 derives only from comprehension.
- **S4** — "Profiles record evidence window, uncertainty, language/domain, policy version; user can
  skip or reset calibration": profile carries `trials_count`, `usable_count`, `first_trial_at`,
  `last_trial_at`, `language`, `domain`, `policy_version`; skip writes a `skipped` profile with no
  evidence; reset deletes profile and run history.
- **S5** — "Protocol state-machine tests; randomized-order reproducibility; incomplete/abandoned
  calibration": trials require an `in_progress` run, in-range unique `trial_index`; `complete`
  requires every trial; `abandon` (or an active-run supersede) produces no profile.
- **S6** — "Profiles record … policy version" and staleness is a recalibration trigger: `get_profile`
  reports `stale` when an evidence-bearing profile's `last_trial_at` is older than 90 days; skipped
  profiles are never stale.

## Tasks

- **T1** (S1, S3, S5, S6) — Domain: `domain/calibration.py` (vocabulary, run/trial/profile models,
  state machine, `derive_profile`), `domain/calibration_passages.py` (synthetic passage set).
- **T2** (S2, S5) — Domain: seeded counterbalanced order assignment at run creation.
- **T3** (S4, S5, S6) — Application: `application/calibration.py` (ownership, audit, run lifecycle,
  trials, profile get/skip/reset), repository port + fakes.
- **T4** (S4) — Persistence: migration `0010_calibration.py` (runs, trials, profiles) + SQL repo.
- **T5** (S1–S6) — API: `/api/v1/calibration` endpoints + schemas + runtime wiring.
- **T6** — Gates: full suite, ruff, mypy, `make ci`; commit; native review; merge; plan.

## Log

- **L1** (2026-10-18) — "Siguiente fase": user authorized Phase 3 (VS3, F5-01..F5-06), starting with
  F5-01. ADR 0028 written (D1 bounded domain, D2 protocol v1, D3 range-or-refusal, D4 state machine,
  D5 skip/staleness/reset, D6 persistence + API).
- **L2** (2026-10-18) — F5-01 closed end-to-end: commit `3886ff2` (14 files, +2081 lines), native
  review `review-7478902a0f865b53` (tier medium, readability + reliability, 2 reviewer slots)
  **APPROVED sin bloqueantes**; 2 hallazgos informativos (R2-get-run-docstring,
  R2-trial-view-duplication; R3-skip-overwrites-active-profile), authority burned
  (`consumed_revision sha256:58c5bc39...`), merge FF → main `3886ff2` + push. Gates: 661 passed /
  44 skipped, ruff, mypy 92 files. Backlog: 33 informativos.
