# RSVP accessibility manual test scripts (F6-03, ADR 0036 D6)

Companion to `audit-checklist.md`. Each script is a concrete session against a running stack
(`make up`, app at `127.0.0.1:8080`). Record the result per script in the release notes; a
failed script blocks the release regardless of automated gates. The representative-user
evaluation is the pilot gate — these scripts prepare for it, they do not replace it.

## MS-1 — Remappable keys end to end (S1, S2)

1. Open a downloaded document in RSVP mode. Confirm Space pauses instantly and the arrows seek.
2. In «Controles de teclado», click «Cambiar» next to «Pausar / Reproducir» and press `p`.
3. Reload the page; confirm `p` pauses and Space no longer does.
4. Try rebinding «Avanzar» onto `p`: the conflict message must name «Pausar / Reproducir» and
   the binding must stay unchanged.
5. Press Escape mid-capture: nothing changes.
6. Clear the stored map (`localStorage.removeItem("rsvp.reader_keymap.v1")`) and reload: the
   defaults return.

## MS-2 — Screen reader pass (S2)

1. With NVDA (Windows) or Orca (Linux), open the RSVP reader and start playback.
2. Confirm speech does not repeat the changing word display (`aria-live="off"`).
3. Tab to the controls: each button announces a meaningful name, not an icon glyph.
4. Open the traditional reader: navigate blocks with the screen reader's block/heading commands.
5. Force a load error (stop the API) and confirm the alert is announced once.

## MS-3 — Zoom 200% and 400% (plan zoom/reflow, S4)

1. Set browser zoom to 200%: the traditional reader must reflow without horizontal scrolling.
2. Set 400%: the RSVP frame keeps the pivot line visible; scrubber and controls stay operable.
3. Set the font scale to 150% at 400% zoom: nothing overlaps and no content is clipped.

## MS-4 — Reduced motion (plan reduced-motion)

1. Enable OS-level "reduce motion", then open the RSVP reader.
2. The ORP pivot must be static; pausing/seeking must not animate.
3. Playback pace must be identical with and without the preference.

## MS-5 — High contrast, automatic and manual (S3)

1. Enable OS high contrast (or DevTools rendering emulation): readers render on solid
   backgrounds with strong borders without any in-app action.
2. Toggle «Alto contraste» in both readers; reload; the choice persists.
3. Verify every state signal (drift warning, sync failure, download state) is readable by text
   alone.

## MS-6 — Preferences are local and separate (S5)

1. Set a keymap, contrast, and font scale; note the three `rsvp.` keys in localStorage.
2. Complete a calibration session and read a document (adaptation data lands elsewhere).
3. Confirm no `rsvp.` preference key changed because of reading activity, and that a private
   window keeps the preferences working for the session without persisting them.
