# F8-01 — Reader reading-experience adaptation (maqueta spec)

Adopt the user's `rsvp-maqueta.html` as the reader's experience spec: pivot-fixed ORP, focus
mode, sentence semantics, reader progress, theme system, shortcuts, traditional word-click, and
an engine policy bump. See ADR 0041 (D1-D10). The maqueta's demo book/tokenizer are not adopted.

## Specs

User decisions (2026-10-19): full package; full maqueta palette as the reader's variable system;
fonts self-hosted via next/font; include the engine paragraph-end pause (plan bump).

- **S1:** "La palabra se alinea por su letra ORP: esa letra no se mueve nunca y las marcas guía
  la señalan." (D1)
- **S2:** "ORP en rojo con contraste suficiente sobre el fondo, en claro y en oscuro." (D2)
- **S3:** "Modo concentración: al reproducir se ocultan cabecera y controles (mueve el ratón para
  verlos)." (D3)
- **S4:** "Al pausar aparece la frase completa con la palabra actual; clic en cualquier palabra
  para saltar a ella." (D4)
- **S5:** "Retroceder y avanzar van por frases, no por fotogramas." (D5)
- **S6:** "Progreso pensado para el lector: capítulo, porcentaje y tiempo restante; marcas de
  capítulo en la barra." + "la velocidad real medida se enseña al pausar." (D6)
- **S7:** "Atajos de teclado, tema claro/oscuro y lectura tradicional que conserva la posición."
  — theme light/dark persisted, speed shortcuts, T opens traditional, Esc closes. (D7, D5, D9)
- **S8:** "Pausas proporcionales a la puntuación y a las palabras largas" — extended with the
  paragraph-end pause via PLAN_VERSION 2 / orp-v2. (D8)
- **S9:** Literata + Inter self-hosted through next/font, zero runtime external requests. (D10)
- **S10:** Traditional reader words are clickable and jump to RSVP at the exact word
  (`?at=<node>&o=<ordinal>`), degrading to the node anchor. (D9)

Constraints that survive untouched: reading events, position persistence, offline fallback,
i18n, RTL by document language, remappable keymap, `prefers-reduced-motion`, support-level label,
drift warning, honest errors.

## Tasks

- **T1** [S1-S10] — ADR 0041 + this feature doc. Route: docs. ✅
- **T2** [S8] — Engine: paragraph-end pause, PLAN_VERSION 2, POLICY orp-v2, golden fixtures. RED→GREEN. ✅ `bd4f820`
- **T3** [S7] — Theme system: paleta variables, ThemeToggle, persistence, prefers-color-scheme default. RED→GREEN. ✅ `ca684c3`
- **T4** [S1,S2] — Pivot-fixed grid + reticle + pivot tokens. RED→GREEN. ✅ `28541ca`
- **T5** [S5] — Sentence navigation (sentence map from plan; keymap sentence actions + defaults). RED→GREEN. ✅ `03ee4b8`
- **T6** [S4] — Pause context sentence with click-to-seek. RED→GREEN. ✅ `cbb18d7`
- **T7** [S6] — Progress panel: chapter meta, percent, time remaining from plan, chapter ticks, measured ppm. RED→GREEN. ✅ `b48be6a`
- **T8** [S3] — Focus mode: chrome fade, peek, keyboard-visible exception. RED→GREEN. ✅ `4d10be1`
- **T9** [S7] — Shortcuts: speed keys, T/Esc, keymap actions, i18n labels. RED→GREEN. ✅ `e88f9f6`
- **T10** [S10] — Traditional word spans + click-to-jump with ordinal anchor. RED→GREEN. ✅ `3a78878`
- **T11** [S9] — next/font Literata + Inter wired into the reader palette. Build-verified. ✅ `14e65c4`
- **T12** [S1-S10] — Gates (`make ci`), merge FF, push, memory.

## Log

- **L1** (2026-10-19) — "Me puedes adaptar el frontend con las especificaciones que te adjunto en
  rsvp-maqueta.html" (file copied to the project root after two failed delivery attempts). Scope
  questions asked; user chose: full package, full maqueta palette, next/font self-hosted, engine
  paragraph-end pause included.
- **L2** (2026-10-19) — T2–T11 closed; web suite 226 passed / 32 files; engine suite green with
  the versioned plan bump; `next build` green (fonts self-hosted, zero runtime external
  requests). Honest notes: T11's build exposed a pre-existing defect — `lib/ui-locale.tsx` used
  `createContext` without `"use client"` — uncovered only because `make ci` never ran a full
  `next build`; repaired in T11's commit. The measured-rate and chapter tests needed mutable
  fixtures (per-test tokens/chapters) after the short demo document ended before the 3-second
  measurement threshold. TraditionalReader tests moved to block-textContent assertions because
  paragraph words are now links.
