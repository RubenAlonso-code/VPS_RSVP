# F5-03 — Training plans and reading-mode profiles

Phase 3 (VS3) package 3: support Study/Speed/Comprehension/Learning practice with conservative
goals and guardrails. ADR: `docs/decisions/0030-training-plans-mode-profiles.md`.

## Specs

- **S1** — "Plans never punish missed sessions or force speed increases": a missed slot stays
  `planned` with no derived penalty anywhere in the vocabulary (no streaks/decay/blocking); a speed
  target must sit inside the user's active calibration range when one exists, else `InvalidPlan`.
- **S2** — "Fixed/manual controls remain available": the mode/plan vocabulary contains no
  enforcement or lock field — mode profiles are descriptive defaults only, pinned by test.
- **S3** — "State transitions": `active → paused → active`, `active|paused → archived` (terminal);
  completions/skips require a `planned` slot; paused plans refuse completions; re-completion and
  re-skip are client errors.
- **S4** — "Timezone/locale": planned dates are computed in the plan's IANA timezone (validated
  with `zoneinfo`); completion day attribution uses the same timezone.
- **S5** — "Skipped session; goal edit; profile reset": skipping is an explicit act distinct from
  missing; goal edits pass the S1 guardrail; archiving (reset) leaves history readable and nothing
  active.

## Tasks

- **T1** (S1, S2, S4) — Domain: `domain/training.py` (mode profiles, plan/session models, bounds,
  guardrail, date computation in tz).
- **T2** (S3, S5) — Application: `application/training.py` (ownership + audit, lifecycle, slot
  transitions, goal edit), repository port + fakes.
- **T3** (S1) — Persistence: migration `0012_training.py` + SQL repo.
- **T4** (S3–S5) — API: `/api/v1/training` routes + schemas + runtime wiring.
- **T5** — Gates: suite, ruff, mypy, `make ci`; commit; native review; merge; task doc closure.

## Log

- **L1** (2026-10-18) — "Haz F5-03": user authorized the package. ADR 0030 written (D1 one active
  plan, D2 descriptive mode profiles, D3 plan-v1, D4 honest misses, D5 speed guardrail vs
  calibration, D6 lifecycle, D7 persistence + API).
- **L2** (2026-10-18) — F5-03 closed end-to-end: commit `5067685` (13 files, +1850 lines), native
  review `review-72707fa3983a3202` (tier medium, readability + reliability, 2 reviewer slots)
  **APPROVED sin bloqueantes**; 2 hallazgos informativos (R2-double-guardrail-on-language-and-target,
  R3-language-edit-skips-guardrail), authority burned (`consumed_revision sha256:146cbb74...`),
  merge FF → main `5067685` + push. Gates: 713 passed / 44 skipped, ruff, mypy 101 files, `make ci`
  verde. Backlog: 37 informativos.
