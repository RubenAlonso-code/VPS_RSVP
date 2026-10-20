# F7-04 — Flashcards and spaced repetition (essential verifiable)

Accepted deterministic or AI candidates become source-linked review items with replaceable scheduling. Scope per user choice: essential verifiable (no HTTP/UI). ADR 0042.

## Specs

- **S1** — "Turn accepted deterministic or AI candidates into source-linked review items with replaceable scheduling." Every item snapshots front/back, `source_ref`, `node_stable_id`, span, `content_version`, provenance; copies are never live views.
- **S2** — "Add candidate review, user acceptance/edit": every item is created in `candidate` (never auto-active, AI or deterministic); only explicit `accept`/`edit` activates; `reject` discards; `suspend`/`resume` supported; grading only from `active`.
- **S3** — "Scheduler port, explicit algorithm/version/parameters": `SchedulerPort.schedule(item, grade, now)` returns interval, `due_at`, and a frozen algorithm snapshot stored on the item.
- **S4** — "Baseline scheduler adapter": SM-2 simplified, algorithm id `srs-sm2-1`, ease 2.5, again→1d, good→6d, ease floor 1.3, all parameters in one frozen dataclass.
- **S5** — "Grade API": grades `again|hard|good|easy` update scheduling through the port; illegal grade targets raise.
- **S6** — "Due queue": `active`, non-stale, `due_at <= now`, ordered `(due_at, item_id)`, deterministic.
- **S7** — "Delayed retention metrics": correct-recall share over grades given at scheduled interval ≥ threshold; wording never promises retention.
- **S8** — "Source-version remapping state": pinning the source `content_version`; a mismatch flags the item stale and drops it from the due queue until remapped; nothing is deleted.
- **S9** — Same-candidate regeneration supersedes (ordinal per `(document_id, source_ref)`, prior content retained verbatim).
- **S10** — "AI candidates do not become active automatically; every item links to source and quality; source changes mark stale mappings" — acceptance criteria of the plan entry, pinned by adversarial fixtures.

## Tasks

- **T1** [S1-S10] — ADR 0042 + this document.
- **T2** [S1,S2,S8] — Domain: `ReviewItem`, state machine, `assert_transition`, stale flag, gradable, algorithm snapshot. RED→GREEN. ✅ `f37d414`
- **T3** [S3,S4] — `SchedulerPort` + `srs-sm2-1` adapter with frozen `Sm2Params` + ten unit vectors. RED→GREEN. ✅ `745a1c9`
- **T4** [S2,S5,S6,S7,S8,S9] — `FlashcardService` + `InMemoryReviewItemRepository`: lifecycle, grading, due queue, stale/remap, retention, supersession. RED→GREEN. ✅ `c056d38`
- **T5** [S10] — Adversarial fixtures: never-auto-active (AI + deterministic), grade-before-acceptance, stale flip, remap restore, supersession verbatim, edit-on-copy. ✅ `6bc4f27`
- **T6** [S1-S10] — Gates (`make ci`), merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "Seguimos con el paquete siguiente". Next pending package identified: F7-04 — flashcards and spaced repetition (last open item of VS5).
- **L2** (2026-10-19) — User choices: "Esencial verificable (como F7-03)" for scope; "SM-2 simplificado (recomendado)" for the baseline scheduler. HTTP API, review UI, offline grade sync and the enrichment reading API remain explicit pendings.
- **L3** (2026-10-19) — T2–T5 closed with 74 flashcard tests (25 domain, 17 scheduler vectors, 22 service, 10
  fixtures); all RED→GREEN except the fixtures (machine already built, F7-03 pattern). Honest notes: one fixture
  was corrected during T5 — `edit` replaces its own ordinal slot, so the right "edits apply to the copy" scenario
  asserts the accepted sibling ordinal stays untouched, not that the edited ordinal keeps old text. Supersession
  discards only pending candidates; accepted/graded items are never changed implicitly. Offline grade sync is out
  of scope with the UI (explicit pending).
