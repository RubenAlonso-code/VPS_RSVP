# ADR 0036: Accessibility foundation (essential, verifiable)

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** RSVP Phase 3 (VS4)
- **Package:** F6-03 — Complete accessibility foundation (scoped by the user to the "essential
  verifiable" option; the full plan spec remains the reference for later packages)

## Context

The plan requires keeping traditional reading first-class and making timed reading controllable:
remappable keyboard controls, focus management, screen-reader navigation, immediate pause, reduced
motion, zoom/reflow, high contrast, configurable typography/ORP, and non-timed alternatives. The
product already has real pieces: immediate pause (Space) and arrow seek in the RSVP reader, a
`prefers-reduced-motion` media block plus a matchMedia hook, roles/aria across readers and library,
and a configurable WPM. Missing: remappable keys, `prefers-contrast` support, configurable
typography, and the audit/manual-verification deliverables.

## Decisions

### D1 — Scope: essential and verifiable; preference sync deferred

This package delivers: remappable keyboard controls with local preferences, high contrast
(automatic media query plus a manual toggle), configurable typography scale, and the audit
checklist with manual test scripts. **Server-side preference sync stays out**; the plan's
acceptance criterion "preferences sync separately from adaptation data" is therefore only
partially met — the separation is structural (a dedicated local namespace, see D5) and the sync is
recorded as pending work in the plan.

### D2 — Remappable keys: small fixed action set, single keys, conflicts rejected

Three RSVP reader actions: `toggle-play`, `seek-forward`, `seek-back` (defaults Space,
ArrowRight, ArrowLeft — the current hardcoded behavior becomes the default map). The traditional
reader keeps its own existing keys this package (its handlers are navigation-only and already
standard). Rules:

- Single keys only, no modifier chords (deferred — a chord needs a capture UX and an escape hatch
  that a small settings control does not have).
- A stored map is **sanitized on load**: unknown actions dropped, missing actions backfilled with
  defaults, and duplicate keys across actions reset to defaults — a key binds to at most one
  action, deterministically.
- A **rebind onto a taken key is rejected** with the conflicting action named in the UI; the user
  frees the key first. Silent swaps would surprise.
- `preventDefault` only for keys the map actually matches, so page-level navigation (screen
  readers, browser shortcuts) keeps working.

### D3 — High contrast: automatic media query plus a manual, persisted toggle

`@media (prefers-contrast: more)` gets a CSS block (automatic, no JS). A manual toggle adds a
`rsvp-high-contrast` class on the reader container, persisted locally (`rsvp.high_contrast`), so
users whose OS preference disagrees with their reading context can override. The toggle is
explicit UI in both readers — color choices must never be the only signal (plan acceptance).

### D4 — Typography scale: one persisted setting, applied via CSS variables

A font scale (0.75 / 1 / 1.25 / 1.5) persists locally (`rsvp.font_scale`) and applies through a
CSS variable on the reader container — the traditional reader's text and the RSVP token size both
derive from it. Zoom/reflow at 200%/400% stays a manual browser-level check (checklist), not an
in-app setting.

### D5 — Preferences live in their own local namespace

All three preferences (keymap, high contrast, font scale) live under the `rsvp.` localStorage
namespace with their own keys — structurally separate from adaptation data (calibration, training,
positions). Storage can be unavailable (private mode): in-memory fallback keeps the session
working, with the honest cost that the preference does not survive a reload (same pattern as the
device id). Server sync is deferred (D1).

### D6 — Verification: decision tests for cores, manual scripts for the senses

Automated tests pin the keymap core (sanitizing, conflicts, persistence fallback) and the
preference reads; the sensory claims (screen readers, 200%/400% zoom, reduced motion, high
contrast) are covered by `docs/a11y/audit-checklist.md` and `docs/a11y/manual-scripts.md`, which
name the representative-user evaluation as the pilot gate — automated scores alone are
insufficient (plan risk note).

## Consequences

- The RSVP reader gains a small controls section (rebind + contrast + font scale) rendered under
  the playback controls; the traditional reader gains the contrast and font controls only.
- The hardcoded Space/Arrow handling disappears into the keymap path — behavior-preserving at
  defaults, pinned by tests.
- A later package adds server-synced preferences in their own API surface; the local namespace
  and the sanitizing rules are designed to move behind that surface unchanged.
