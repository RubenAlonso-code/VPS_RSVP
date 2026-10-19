# F6-03 — Complete accessibility foundation (essential, verifiable)

Complete accessibility foundation for F6-03, scoped by the user to the "essential verifiable"
option (ADR 0036): remappable keyboard controls with local preferences, high contrast, configurable
typography, and the audit/manual-verification deliverables. Preference sync is deferred (D1).

## Specs

- **S1:** "Add remappable keyboard controls" — the three RSVP actions (`toggle-play`,
  `seek-forward`, `seek-back`) are remappable; Space/ArrowRight/ArrowLeft remain the defaults;
  a rebind onto a taken key is **rejected** with the conflicting action named in the UI; the map
  persists locally and survives a reload; unknown/colliding stored maps sanitize to defaults.
- **S2:** "immediate pause" — Space (or the mapped key) toggles playback immediately at any frame;
  only matched keys call `preventDefault`.
- **S3:** "high contrast" — `@media (prefers-contrast: more)` applies automatically without JS;
  the manual toggle persists locally and both readers expose it.
- **S4:** "configurable typography" — the font scale (0.75/1/1.25/1.5) persists locally and
  applies to the traditional text and the RSVP tokens through a CSS variable.
- **S5:** "preferences sync separately from adaptation data" — preferences live under their own
  `rsvp.` local namespace; **server sync is deferred** and recorded as pending in the plan
  (honest partial acceptance, ADR 0036 D1/D5).
- **S6:** "Automated rules plus keyboard, screen reader, 200%/400% zoom, reduced-motion, and
  high-contrast manual checks" — `docs/a11y/audit-checklist.md` and `docs/a11y/manual-scripts.md`
  exist and name the representative-user evaluation as the pilot gate.

## Tasks

- [x] **T1** [S1-S6] — ADR 0036 + this feature doc. Route: docs. Commit: `feat(a11y): plan F6-03`.
  Evidence: `50cde24` — ADR 0036 (D1-D6) + this document.
- [x] **T2** [S1,S2] — reader-keys core: actions, defaults, sanitizing on load, conflict-rejecting
  rebind, localStorage persistence with in-memory fallback. RED→GREEN. Route: inline.
  Evidence: `950374b` — reader-keys core: defaults, sanitizing, conflict-rejecting rebind, storage with in-memory fallback; 12 decision tests.
- [x] **T3** [S1,S2] — KeymapControls UI (rebind buttons showing current key + conflict message) and
  wiring in RsvpReader (all three actions) — the traditional reader keeps its standard keys.
  Route: inline.
  Evidence: `88dd627` — KeymapControls (capture, conflict message naming the action, Escape cancel) + RsvpReader wired through actionForKey; 16 tests.
- [x] **T4** [S3,S4] — `prefers-contrast` CSS block, manual high-contrast toggle (both readers,
  persisted), font scale control (persisted, CSS variable). RED→GREEN for the persistence cores.
  Route: inline.
  Evidence: `7960f0e` + `775cc91` — reader-prefs cores + ReadingPreferences in both readers + reader.css (prefers-contrast block, manual toggle class, font-scale variable); 21 tests.
- [x] **T5** [S6] — audit checklist + manual scripts under `docs/a11y/`. Route: docs.
  Evidence: `3e472a2` — audit checklist (6 sections) + 6 manual scripts; pilot gate named.
- [x] **T6** [S1-S6] — full suites, `make ci`, plan marks, native review, merge FF, push.

  Evidence: `make ci` green; native assess: medium, reviewDue=false (under budget) — no native review started per the entry rule; writer self-verification + gates cover the tier.
## Log

- **L1** (2026-10-19) — "F6-03" (user launched the package after closing the round-3 triage).
  Scope question asked; user picked "1. Esencial verificable (recomendado)": remappable controls
  with local preferences, high contrast + configurable typography in the reader, audit checklist +
  manual scripts; preference sync documented as pending. Explored first: Space/Arrow handlers and
  `prefers-reduced-motion` (matchMedia hook + `reader.css` block) already exist; `prefers-contrast`,
  remapping, typography scale, and the audit deliverables do not.
- **L2** (2026-10-19) — All tasks landed on `feature/f6-03-accessibility` with
  RED→GREEN for both cores. Scope kept per L1: preference sync stays local-only (D1/D5) and is
  recorded as pending in the plan; the acceptance criterion "preferences sync separately from
  adaptation data" is met structurally (own `rsvp.` namespace) but not server-side yet.
