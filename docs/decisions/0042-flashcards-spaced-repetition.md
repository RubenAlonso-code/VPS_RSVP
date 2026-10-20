# ADR 0042: Flashcards and spaced repetition (F7-04, essential verifiable scope)

**Status:** Accepted
**Date:** 2026-10-19
**Related:** ADR 0029 (deterministic assessment), ADR 0038 (model gateway policy boundary), ADR 0040 (grounded LLM enrichment), F5-02, F7-03, F7-04 of `docs/architecture/PLAN_RSVP.md`.

## Context

VS5 closes with F7-04: accepted deterministic (F5-02 question bank) or AI (F7-03 enrichment items) candidates become source-linked review items with replaceable scheduling. The user chose the **essential verifiable scope** (same pattern as F7-03): state machine, scheduler port, baseline adapter, repository, and adversarial fixtures — no HTTP API, no UI. Enrichment's own reading API/UI remains pending from F7-03 and is not re-opened here.

Candidate sources that already exist:
- Enrichment items (ADR 0040): `summary | concepts | vocabulary | questions`, each with text and citations (`node_stable_id` + char span), stored with `content_version`, `model_version`, `schema_version`.
- Deterministic assessment questions (ADR 0029): `node_stable_id`-anchored, versioned.

Plan acceptance criteria: AI candidates never become active automatically; every item links to source and quality state; source changes mark stale mappings. Plan risks: keep the scheduler replaceable; do not imply algorithm output guarantees retention.

## Decisions

**D1 — Review items are explicit copies, never live views.** A review item snapshots `front`/`back` text, `source_ref` (kind + stable identifier of the originating artifact/question), `node_stable_id`, char span, `content_version` of the source text, and provenance (`ai_candidate | deterministic | user_edited`). Edits apply to the copy; the enrichment artifact is never mutated.

**D2 — Two-stage acceptance, machine-enforced.** Every item is created in `candidate` state regardless of origin — including deterministic ones. Only an explicit `accept` or `edit` moves it to `active`. `assert_transition` raises on illegal moves; no implicit activation path exists (plan SG: "Flashcards require validation or explicit user acceptance").

**D3 — One quality state machine, terminal states.** `candidate → active | discarded`; `active → suspended | discarded`; `suspended → active | discarded`. Grading is legal only from `active`; grading anything else raises. Like ADR 0040 D3, illegal transitions throw instead of guessing.

**D4 — Scheduler behind a port; algorithm identity is data.** `SchedulerPort.schedule(item, grade, now)` returns an explicit result: `interval_days`, `due_at`, and a frozen `algorithm` snapshot (`name`, `version`, `params`). The item stores the snapshot used for its last grade. The port has no domain imports; adapters are swappable without touching the state machine.

**D5 — Baseline adapter: SM-2 simplified (`srs-sm2-1`).** Initial ease 2.5. Grades `again | hard | good | easy`: again → ease −0.2 (floor 1.3), interval resets to 1 day; good → first review stays at 6 days, subsequent reviews scale the interval by ease; easy → ease +0.15 and interval ×ease×1.3 (first review included: 6×ease×1.3); hard → ease −0.15, first review stays at 6 days and a below-initial interval repeats itself, otherwise the interval scales ×1.2. This mirrors SM-2's own interval chain (I(2) = 6, I(n) = I(n−1)·EF). All parameters live in one frozen `Sm2Params` dataclass. Changing parameters or the formula is a new algorithm version, never a silent edit.

**D6 — Stale mapping is detected, not prevented.** A review item pins the source `content_version`. The service exposes `mark_stale_if_source_changed(item, current_content_version)`: a mismatch flags the mapping `stale` (a non-terminal annotation retained on the item) and excludes it from the due queue until remapped. Retention is an annotation, not a deletion: the item and its history survive.

**D7 — Due queue is deterministic and state-gated.** `due_items(document_id, now)` returns `active`, non-stale items with `due_at <= now`, ordered by `(due_at, item_id)`. No randomness, no hidden limits.

**D8 — Delayed retention is a plain count, not a promise.** `retention_rate(document_id, min_interval_days)` reports correct-recall grades (`good | easy`) over grades given when the scheduled interval was ≥ the threshold. Docs/strings say "measure", never "guarantee" (plan risk honored).

**D9 — Same-candidate supersedes, never duplicates.** Creating a second review item from the same `source_ref` supersedes the previous one (ordinal per `(document_id, source_ref)`, previous content retained verbatim, queryable). This mirrors ADR 0040 D4.

## Scope boundary

In scope: domain machine, scheduler port + `srs-sm2-1`, service, in-memory repository, adversarial fixtures, unit vectors for the scheduler. Out of scope (honest pendings): HTTP API, review UI, offline grade sync (needs the UI), persistent SQL repository, and the enrichment reading API from F7-03.

## Consequences

- No AI output can reach the review loop without an explicit human accept/edit (D2), and grading is impossible outside `active` (D3).
- The scheduler is a port with a frozen parameter snapshot per grade (D4/D5), so scheduling history is auditable and replaceable.
- Stale mappings degrade honestly out of the due queue instead of showing outdated material (D6).
- The same fixture discipline as F7-03 applies: adversarial cases (never-auto-active, grade-on-candidate, stale flip, supersession) are pinned by tests.
