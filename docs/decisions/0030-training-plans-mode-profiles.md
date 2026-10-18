# ADR 0030 — Training plans and reading-mode profiles (F5-03)

## Context

VS3 supports structured practice. The plan's constraints are unusually strict and they shape this
design: **plans never punish missed sessions or force speed increases**, fixed/manual controls
remain available, and a UI mode must never be conflated with adaptation authorization (F8's later
concern). Prerequisites F5-01 (calibration profiles) and F5-02 (assessment) are done, so a speed
goal can be checked against measured evidence instead of ambition.

## Decisions

### D1 — Bounded domain, one active plan per user

`app/domain/training.py` owns the mode vocabulary, plan and session models, and the guardrails.
Exactly one plan may be `active` per user; creating a new plan archives the old one (supersede,
same posture as calibration's single-active run). A plan is scoped `(tenant, user)`.

### D2 — Four modes with declared profiles

`TrainingMode`: `study | speed | comprehension | learning`. Each mode has a `TrainingModeProfile`
(domain constant): intent description, default session length, and whether a WPM target is
meaningful. The profiles are **descriptive defaults, never enforcement**: no field anywhere in the
vocabulary can lock the reader into a mode or forbid manual/fixed WPM — that absence is deliberate
and pinned by test. A mode is guidance about how a user wants to practice, not authorization for
the system to change their pacing (that is F8's gated territory).

### D3 — Plan schema (`plan-v1`)

`plan_id`, `tenant_id`, `user_id`, `mode`, `weekly_sessions` (1–7), `session_minutes` (5–120),
`target_wpm` (only meaningful in `speed` mode, optional), `language` (optional, for the calibration
guardrail), `timezone` (IANA, validated with `zoneinfo`), `reminder_enabled`, `reminder_time`
(HH:MM, stored; **no scheduler exists in v1** — delivery is future work and the API says so),
`status` (`active | paused | archived`), timestamps.

### D4 — Session slots, honest misses

Creating a plan materializes `HORIZON_WEEKS (4) × weekly_sessions` day slots, each with a planned
date computed in the plan's timezone from the start date. A slot is `planned | completed |
skipped`. Completing or skipping requires `planned` (re-completion and re-skipping are client
errors). A **missed session is nothing**: the slot simply stays `planned` — there are no streaks,
no decay, no blocking, no guilt mechanics anywhere in the vocabulary. Skipping is an explicit,
honest user act, distinct from missing.

### D5 — Speed guardrail against calibration evidence

When a plan carries `target_wpm` **and** a `language`, and the user's calibration profile for that
language (domain `general`) is `active` with a range, the target must satisfy
`recommended_low <= target <= recommended_high`. An out-of-range target is rejected (`InvalidPlan`)
with the message telling the user to recalibrate or lower the goal — the plan refuses to institutionalize
a speed the evidence does not support. Without a profile (skipped, stale, or absent) the target is
accepted as plain guidance, recorded as such. Goal edits run through the same guardrail.

### D6 — Lifecycle and reset

`active → paused → active` (resume) and `active | paused → archived` (terminal). Archiving is the
reset path: the plan and its slots stay readable as history but nothing is active. A paused plan
refuses completions (the user paused on purpose); archived refuses everything but reads.

### D7 — Persistence and API

Migration `0012_training.py`: `training_plans` and `training_sessions` (FK to the plan; unique
`(plan_id, day_index)`). Port in `application/ports.py`, in-memory mirror with the same keys, SQL
implementation. API under `/api/v1/training`:

- `GET /profile` — the four mode profiles (static definitions).
- `POST /plans`, `GET /plans/active`, `PATCH /plans/{plan_id}` (goal edit / pause / resume),
  `DELETE /plans/{plan_id}` (archive).
- `GET /plans/{plan_id}/sessions`, `POST /plans/{plan_id}/sessions/{day_index}/complete`,
  `POST /plans/{plan_id}/sessions/{day_index}/skip`.

Ownership is per user (no document involved); denials audited like the other services.

## Consequences

- The deliverable "Training plan API/UI" ships the API contract; UI wiring follows, as in F5-01/F5-02.
- Reminders are stored preferences only in v1; a real delivery channel must arrive as its own
  reviewed package rather than a silent cron.
- There is deliberately no success metric, streak, or score in this package: outcomes belong to
  F5-04's transparent statistics, built from raw signals, not from plan pressure.
