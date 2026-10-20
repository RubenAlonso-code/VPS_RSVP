# ADR 0045: Explanation, undo, and fixed-mode escape hatch (F8-03, essential verifiable)

**Status:** Accepted
**Date:** 2026-10-19
**Related:** ADR 0043 (adaptation policy boundary), ADR 0044 (adaptive control loop), F8-03 of `docs/architecture/PLAN_RSVP.md`.

## Context

The loop now produces bounded, auditable decisions (ADR 0043/0044). F8-03 keeps the user in control of every automatic change: display what changed and why, one-click undo, pause after undo or negative feedback, exposed history, and full disable. The user chose the **essential verifiable scope** (sixth consecutive): deterministic explanation, bounded undo, pause/disable state machine, and an auditable history — service level only, no UI, no HTTP, no E2E.

## Decisions

**D1 — Explanation is derived, never authored ad hoc.** `explain_decision(record)` renders a deterministic reader-facing line from the record alone: what changed (action, signed delta, from→to), why (each reason code mapped to fixed copy), and the policy version. Same record ⇒ same explanation, byte-identical. Reason codes unknown to the copy map render as their raw code — never silently dropped.

**D2 — Undo is bounded and restores the prior target.** `undo` reverts the last applied change (the latest `increase`/`decrease` record): the pacing target returns to that record's `current_target_wpm` — a value that was already clamped, so the restored plan is bounded by construction. Undoing with no applied change raises instead of guessing. Undo never edits history: records stay append-only; the undo is a separate event.

**D3 — Undo pauses the loop.** After an undo (or an explicit user pause), the controller produces no new decisions for that reader until an explicit resume. Paused and disabled readers get `None` from `evaluate` — no record, no checkpoint advance (D4 acceptance: disabling prevents new decisions; pausing prevents automatic changes).

**D4 — Disable is the full opt-out; pause is temporary.** Both block evaluation. `disable` is the fixed-mode escape hatch (explicit re-enable required); `pause`/`resume` is the reversible state undo and negative feedback set. Both are per-reader store state, and every transition is an auditable event.

**D5 — The loop's write surface is the pacing target only.** Decision records and adaptation events carry no accessibility fields (font scale, theme, ORP preferences, reduced motion). This is pinned structurally: a test inspects the dataclass field sets, so a future field cannot silently widen the surface. Accessibility settings are never overwritten — by construction, not by convention.

**D6 — History is the audit trail.** `history(reader)` interleaves decision records and control events (undo, pause, resume, disable, enable) in append-only order with timestamps. F8-03's UI (pending) renders it; the service only stores and returns it.

**D7 — No manipulative defaults.** Nothing here enables adaptation, selects a mode, or changes a default: fixed mode remains the complete product path (ADR 0043 D6), and every control in this package is user-initiated. Opt-in and explanation copy still require product/privacy review before any UI ships — noted as the pending surface.

## Scope boundary

In scope: `explain_decision`, pause/resume/disable/enable state machine, bounded undo, history, structural accessibility pin, controller gating. Out of scope (honest pendings): UI controls, screen-reader announcements, E2E explanation/undo/disable flows, HTTP endpoints, offline/reload behavior of the controls, and copy review.

## Consequences

- Every automatic change is explainable, reversible, and pausable; full disable blocks decisions at the source (D3/D4).
- History plus the F8-01 log gives a complete audit trail without new storage concepts (D6).
- The phase 6 exit criteria (explained, versioned, reversible, separately consented decisions; fixed mode fully functional) are satisfied at the service level; the consented-UX part awaits the UI.
