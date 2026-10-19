# F6-04 — Localization and language-aware processing policy (essential, verifiable)

Localization framework and language policy for F6-04, scoped by the user to the "essential
verifiable" option (ADR 0037): ICU-lite catalog with es/en plus the RTL pseudo-locale, a local
locale preference, Intl formatting, document-script-driven RTL, and the support-level registry.
Versioned tokenizers/frequency lists and non-word display-rate units are deferred (D1).

## Specs

- **S1:** "ICU catalogs" — a typed catalog (`es`, `en`, pseudo-locale `ar-XB`) with `{name}`
  placeholders; lookup falls back `locale → es`; plurals resolve through `Intl.PluralRules`.
- **S2:** "UI locale does not overwrite document language" — the UI locale lives in
  `rsvp.locale` (local) and never writes document metadata; canonical BCP-47 tags stay
  server-owned.
- **S3:** "LTR/RTL support" — readers set `dir` from the document language's primary subtag
  (`ar`, `he`, `fa`, `ur` → `rtl`); the pseudo-locale forces RTL in the shell for testing.
- **S4:** "at least one test locale and RTL pseudo-locale" — `ar-XB` transforms the English
  catalog into wrapped, accented text and is selectable from the same locale switch.
- **S5:** "linguistic policy registry … expose support levels explicitly" — primary-subtag →
  `validated | experimental | unsupported`, surfaced for the document language in the readers;
  `unsupported` labels but does not block.
- **S6:** "Pseudo-localization, RTL visual tests, pluralization, mixed-script fixtures, locale
  switching" — automated decision tests pin the cores; `docs/i18n/manual-scripts.md` covers the
  visual/sensory checks.

## Tasks

- [x] **T1** [S1-S6] — ADR 0037 + this feature doc. Route: docs. Commit: `feat(i18n): plan F6-04`.
  Evidence: `4c84787` — ADR 0037 (D1-D7) + this document.
- [x] **T2** [S1] — i18n core: typed catalog, `t()` lookup with fallback chain, interpolation,
  plural selection via `Intl.PluralRules`, `ar-XB` transformation. RED→GREEN. Route: inline.
  Evidence: `66e56f1` — i18n core: typed catalog, fallback chain, Intl.PluralRules plurals, ar-XB transform; 8 decision tests.
- [x] **T3** [S2] — `rsvp.locale` preference core + locale switch in the app shell + migrate the
  login, library, and reader surfaces to the catalog + `Intl.DateTimeFormat` dates in the
  library. RED→GREEN for the preference core. Route: inline.
  Evidence: `3b4a40b` + `fbd3402` — rsvp.locale core, LocaleSelector, provider with persisted-preference fallback, login/library/readers migrated, Intl dates; 168 web tests green.
- [x] **T4** [S3,S4] — direction core (primary subtag → `rtl`) driving reader containers; the
  pseudo-locale forces shell RTL; CSS logical properties where direction matters. RED→GREEN.
  Route: inline.
  Evidence: `70b3dd1` + `8e8d5fc` — reading-direction core, language added to /tokens (RED→GREEN, contracts regenerated), dir on both readers, pseudo-locale shell flip, logical CSS; 25 tests.
- [x] **T5** [S5,S6] — support-level registry consulted by the readers (badge, `unsupported` labels
  without blocking) + `docs/i18n/manual-scripts.md`. Route: inline/docs.
  Evidence: `0a49599` — support-level registry in the engine + RsvpReader badge + docs/i18n/manual-scripts.md (MS-I1..I5); 32 engine tests.
- [x] **T6** [S1-S6] — full suites, `make ci`, plan marks, native assess, merge FF, push.

  Evidence: `make ci` green after one ESLint fix (locale dep in LogoutButton); native assess below.
## Log

- **L1** (2026-10-19) — "F6-04" (user launched the package after closing F6-03). Scope question
  asked; user picked "1. Esencial verificable (recomendado)": catalog + locale preference +
  Intl formatting + RTL support + support-level registry; versioned tokenizers/frequency lists
  and non-word display-rate units documented as pending. Explored first: user language
  correction already exists (ADR 0026 D4), document language is optional BCP-47 (F2-02), no i18n
  infrastructure or direction handling exists, the engine times words (wpm).
- **L2** (2026-10-19) — All tasks landed on `feature/f6-04-localization` with RED→GREEN
  for the four cores (i18n, locale-pref, reading-direction, policy). Deferred scope per L1/D1:
  versioned tokenizers/frequency lists and non-word display-rate units stay pending in the plan.
  Deviation note: the support badge ships in the RSVP reader only — the traditional reader does
  not apply the timing model, so a level label there would be decoration.
- **L3** (2026-10-19) — `make ci` failed once at lint (react-hooks/exhaustive-deps: the migrated
  `handleLogout` reads `locale` without declaring it); fixed with the dependency named, gate green.
