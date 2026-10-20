# F8-03 — Explanation, undo, and fixed-mode escape hatch (essential verifiable)

Keep the user in control of every automatic change (plan Phase 6). Scope per user choice: essential verifiable (service level; UI/E2E pending). ADR 0045.

## Specs

- **S1** — "Display what changed and why": `explain_decision(record)` deterministically renders action, signed delta, from→to, per-reason copy, and policy version; identical records give identical explanations.
- **S2** — "Add one-click undo": undo reverts the last applied change to its already-clamped `current_target_wpm`; no applied change raises; records stay append-only (undo is an event, not an edit).
- **S3** — "Pause adaptation after undo/negative feedback": undo and explicit pause set the paused flag; the controller produces no new decisions until resume.
- **S4** — "Allow full disable": disabled readers get no decisions at all (`evaluate` returns None); re-enable is explicit and audited.
- **S5** — "Expose history": records and control events (undo, pause, resume, disable, enable) interleave in append-only order per reader.
- **S6** — "Accessibility settings are never overwritten": records and events carry no accessibility fields — pinned structurally by inspecting the dataclass field sets.
- **S7** — "Avoid manipulative defaults": every control is user-initiated; nothing enables adaptation or changes defaults; fixed mode stays a complete path.

## Tasks

- **T1** [S1-S7] — ADR 0045 + this document.
- **T2** [S1] — `explain_decision` in the domain: copy map, deterministic rendering, unknown reasons preserved. RED→GREEN. ✅ `de5e750`
- **T3** [S3,S4] — Pause/disable/enable/resume store flags + controller refuses paused/disabled readers (None, no checkpoint advance). RED→GREEN. ✅ `d689900`
- **T4** [S2,S5,S6] — Bounded undo + control events + interleaved history + structural accessibility pin. RED→GREEN. ✅ `ae45163`
- **T5** [S1-S7] — Gates (`make ci`), merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F8-03" — the plan's F8-03 (explanation, undo, fixed-mode escape hatch), last package of Phase 6. Scope chosen: "Esencial verificable (recomendado)" — deterministic explanation, bounded undo, pause/disable state machine, auditable history, structural accessibility pin; UI controls, screen-reader announcements, E2E flows, HTTP and copy review stay explicit pendings.
- **L2** (2026-10-19) — T2–T4 closed with 28 new tests (7 explanation, 9 controls, 12 undo/history; 105/105 across the whole adaptation suite); RED→GREEN in all three (ImportError/AttributeError observed first). Honest notes: a truncated test file was rewritten before RED; a fragile textual reorder script mangled `application/adaptation.py` (duplicated `@dataclass` decorator + leftover class fragment) — repaired with two surgical edits and the whole-file-rewrite lesson re-confirmed; two E501 lines wrapped. Phase 6 exit criteria: simulations bounded/non-oscillatory ✅ and fixed mode fully functional ✅ are met; "separately consented" waits for the consent UX surface (unchecked in the plan on purpose).
