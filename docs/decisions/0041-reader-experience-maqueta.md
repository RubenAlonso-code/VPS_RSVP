# ADR 0041: Reader reading-experience adaptation (maqueta spec, package F8-01)

Date: 2026-10-19. Status: accepted.

The user supplied `rsvp-maqueta.html`, a single-file RSVP reader prototype, as the specification
for the reader's reading experience. This ADR records what we adopt, what we already exceed, and
the contracts the adoption changes. The maqueta's demo book and inline tokenizer are NOT adopted:
the deterministic engine (F3-02) already covers punctuation, long words, URLs, abbreviations, and
versioned policy; the readers keep their backend integration (events, positions, offline, i18n,
a11y, remappable keys).

## D1: Pivot-fixed word alignment (the pivot letter never moves)

The RSVP word renders in a CSS grid of three columns — lead text right-aligned to the pivot
column, pivot letter fixed at the stage's center, trailing text left-aligned — so the optimal
recognition point never changes screen position between words. Top and bottom reticle lines carry
a center mark that points at the pivot. `prefers-reduced-motion` still disables any pivot
animation (F6-03 pin preserved).

## D2: Pivot contrast as color tokens

The pivot is red with sufficient contrast in both themes (`#cf3426` on light, `#ff6a58` on dark),
defined as theme variables, never inline literals.

## D3: Focus mode

While playback runs, the chrome (header, context line, controls) fades to `opacity: 0` with
`pointer-events: none`; moving the pointer reveals it again ("peek") for 1.8 s. Keyboard focus
never hides: any element receiving focus forces the chrome visible. Pausing restores the chrome.

## D4: The full sentence appears on pause; clicking a word seeks to it

Sentences are derived from the plan's own frames using the engine's `isSentenceEnd` — no second
tokenizer. On pause the current sentence renders with the current word highlighted; clicking any
word in it seeks to that word's frame (token identity: node + ordinal). While playing, the line
is hidden.

## D5: Sentence navigation replaces frame jumps on the directional actions

The seek-forward/seek-back actions move by sentence (the maqueta's ←/→), not ±10 frames. The
remappable keymap (F6-03) gains speed-up/speed-down actions (↑/↓ by default). Existing custom
keymaps keep their bound keys; new actions start at the maqueta's defaults and are rebindable.

## D6: Reader progress: chapter, percent, time remaining, chapter ticks, real measured rate

The progress panel shows chapter `X de Y`, percent, and time remaining computed exactly from the
plan's per-frame `duration_ms` (the plan never estimates its own cost). Chapter ticks come from
the canonical node list (headings have no tokens, so chapters arrive as node ranges, mapped to
frame ranges via token node ids); without node data the bar degrades honestly to a plain
scrubber. On pause, the reader shows the *measured* rate — actually presented words over actually
elapsed play time — next to the plan's theoretical effective rate.

## D7: Theme system: the maqueta palette as the reader's variable system

The maqueta's light (cream paper / ink) and dark (carbon) palettes become CSS custom properties
scoping the whole reader (RSVP and traditional). `prefers-color-scheme` is the default; an
explicit user choice persists in localStorage and wins until cleared. The toggle lives in the
reader header.

## D8: Engine policy bump: paragraph-end pause (PLAN_VERSION 2)

`buildPlan` applies a paragraph-end pause (1.6x, taking `max` with the other factors — one cause
wins, as today) to a frame whose last token is the last token of its node (a node boundary is a
`node_stable_id` change). `PLAN_VERSION` bumps to 2 and `POLICY_VERSION` to `orp-v2`; golden-plan
fixtures regenerate. Plans are built client-side only, so no server contract changes; older
cached plans are rejected by version mismatch and rebuilt.

## D9: Traditional-reader word click jumps to RSVP at that word

In the traditional reader, each word of a paragraph is a plain span carrying its token identity;
clicking one switches to RSVP with the anchor `?at=<node>&o=<ordinal>` (the ordinal refines
`nodeToFrameIndex` to the exact frame). Without a matching ordinal the switch degrades to the
node anchor — the F3-05 behavior. Word spans remain non-interactive elements for keyboard users
(no new tab stops): the switch stays keyboard-reachable through ModeSwitch.

## D10: Fonts self-hosted via next/font

Literata (reading face) and Inter (UI face) load through `next/font/google`, which downloads at
build time and serves them self-hosted — zero runtime external requests, PWA-offline safe.

## Consequences

- The reader gains a theme system, focus mode, sentence semantics, and a reader-grade progress
  panel; the engine gains one versioned pause factor.
- Keymap persistence gains two actions; old stored maps remain valid (missing actions default).
- The URL contract for mode switching gains the optional `o` (ordinal) parameter; it is
  additive and absent by default.
