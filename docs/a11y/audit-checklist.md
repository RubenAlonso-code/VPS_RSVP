# RSVP accessibility audit checklist (F6-03, ADR 0036 D6)

Automated scores are insufficient (plan risk note): every release that touches the readers walks
this checklist by hand. Each item cites the spec it protects. The representative-user evaluation
remains the **pilot gate** — a checklist pass never substitutes it.

## Keyboard (S1, S2)

- [ ] Space pauses immediately at any frame, including mid-word (S2).
- [ ] ArrowRight/ArrowLeft seek ±10 frames; seek from the first frame clamps, never errors.
- [ ] Rebinding: reader controls → «Cambiar» → press the new key; the binding updates and
      survives a reload (F6-03 S1).
- [ ] Rebinding onto a taken key is refused with the conflicting action named; nothing changes.
- [ ] Escape cancels a capture without touching bindings.
- [ ] Only matched keys are captured: browser and screen-reader shortcuts still work while the
      reader has focus.
- [ ] Traditional reader: j/k, ArrowDown/ArrowUp, Home/End navigation unchanged.

## Screen reader (S2, plan "screen-reader navigation")

- [ ] The word display is `aria-live="off"` — speech does not fight the RSVP cadence.
- [ ] Playback status (frame counter, wpm) is announced on demand, not continuously.
- [ ] The rebinding control announces its state: current binding, capture prompt, and the
      conflict message (`role="status"`).
- [ ] The traditional reader's block list is navigable by heading/landmark and by block focus.
- [ ] Load errors are `role="alert"`; sync failures keep their reason visible (F6-02 S4).

## Zoom and reflow (plan "200%/400% zoom", S4)

- [ ] At 200% browser zoom the traditional reader reflows without horizontal scrolling.
- [ ] At 400% the RSVP frame keeps its pivot visible and the controls stay reachable.
- [ ] The font-scale setting (75/100/125/150%) composes with zoom instead of fighting it.

## Reduced motion (plan "reduced-motion")

- [ ] With `prefers-reduced-motion: reduce`, the ORP pivot is still (`.rsvp-orp-still`) and no
      transition animates reader feedback.
- [ ] Playback timing itself is untouched — motion preference changes presentation, never pace.

## High contrast (S3)

- [ ] With `prefers-contrast: more`, the reader renders on solid backgrounds with strong borders
      (automatic CSS block, no JS).
- [ ] The manual «Alto contraste» toggle works in both readers and survives a reload.
- [ ] Color is never the only signal: drift warnings, sync failures, and download states all
      carry text.

## Preferences (S5)

- [ ] The three preferences (keymap, contrast, font scale) live under `rsvp.` and never touch
      adaptation data (calibration, training, positions).
- [ ] With storage unavailable (private mode), the session still honors the preferences; they do
      not survive a reload — the honest cost, documented in ADR 0036 D5.
