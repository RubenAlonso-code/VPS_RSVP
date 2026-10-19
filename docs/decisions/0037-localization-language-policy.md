# ADR 0037: Localization and language-aware processing policy (essential, verifiable)

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** RSVP Phase 3 (VS4)
- **Package:** F6-04 — Add localization and language-aware processing policy (scoped by the user
  to the "essential verifiable" option; the full plan spec remains the reference for later work)

## Context

The plan requires separating localized UI from language-specific tokenization/calibration: ICU
catalogs, locale-aware formatting, LTR/RTL support, user language correction, versioned
tokenizers/frequency lists, and non-word display-rate units. The product already has real pieces:
user language correction exists (ADR 0026 D4 — a BCP-47 tag re-extracts the document), the API
treats document language as optional BCP-47 metadata (`canonical.py`, F2-02), and the readers
render fixed Spanish strings with no i18n infrastructure and no direction handling. The RSVP
engine times words (wpm).

## Decisions

### D1 — Scope: essential and verifiable; tokenizers and display-rate units deferred

This package delivers: the localization framework (catalog, lookup, preference, selector), a test
locale and an RTL pseudo-locale, locale-aware formatting for the dates the library shows, RTL
direction support driven by the document's script, and the linguistic policy registry with
explicit support levels. **Versioned tokenizers/frequency lists and non-word display-rate units
stay out** — they are engine work with calibration implications and are recorded as pending in
the plan.

### D2 — Catalog: typed ICU-lite templates, no runtime ICU dependency

A typed TS catalog per locale (`es`, `en`, plus the pseudo-locale) with message templates using
`{name}` placeholders, resolved by a small lookup with an explicit fallback chain
(`locale → es`). Plurals resolve through `Intl.PluralRules` when a message needs them — the
platform ICU, not a bundled one. A runtime message-format dependency would buy machinery the
current string surface does not need and would grow the bundle; the typed catalog keeps every
string greppable and every key checked at compile time.

### D3 — UI locale and document language stay separate namespaces

The UI locale lives in the `rsvp.` local namespace (`rsvp.locale`, ADR 0036 D5 pattern) and never
overwrites the document language: canonical language tags and node language overrides remain
server-owned BCP-47 metadata. The acceptance criterion "UI locale does not overwrite document
language" is enforced by construction — nothing in the catalog path can write to document
metadata.

### D4 — RTL is driven by the document's script, not the UI locale

The readers set `dir` from the document language's primary subtag (Arabic, Hebrew, Persian, Urdu
→ `rtl`) — reading direction belongs to the content. The UI chrome keeps the shell's direction.
The RTL pseudo-locale `ar-XB` (the Chrome pseudo-locale convention) translates the English
catalog into wrapped, accented text and forces RTL in the shell, so pseudo-localization and RTL
visual checks use the same switch.

### D5 — Linguistic policy registry: explicit support levels

A registry maps a language's primary subtag to a support level (`validated`, `experimental`,
`unsupported`) for the RSVP timing model — the plan's risk note ("a language may be
UI-supported before its RSVP linguistic model is validated") becomes a visible property. The
readers surface the level for the document's language; `unsupported` does not block reading (the
engine still times words) but labels it honestly.

### D6 — Locale-aware formatting through the platform `Intl`

Dates shown in the library format through `Intl.DateTimeFormat(uiLocale)`; numbers through
`Intl.NumberFormat` where they appear. No custom formatting logic.

### D7 — Verification: decision tests for the cores, manual scripts for the senses

Automated tests pin the catalog lookup, fallback chain, plural selection, pseudo-locale
transformation, locale preference, direction mapping, and support-level lookup. The sensory
claims (RTL visual review, mixed-script fixtures, locale switching under a real browser) live in
`docs/i18n/manual-scripts.md` alongside the audit checklist discipline of ADR 0036 D6.

## Consequences

- The catalog module becomes the single source of user-facing strings for the migrated surfaces
  (login, library, readers); new UI takes strings from the catalog by convention.
- The engine package gains the policy registry without timing changes — no calibration behavior
  moves in this package.
- A later package adds versioned tokenizers/frequency lists and non-word display-rate units
  behind the same registry, and can add locales by extending the catalog only.
