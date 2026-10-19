# RSVP i18n manual test scripts (F6-04, ADR 0037 D7)

Companion to the audit-checklist discipline of ADR 0036 D6: the sensory claims of localization
run by hand against a running stack (`make up`, app at `127.0.0.1:8080`). Record the result per
script in the release notes; a failed script blocks the release regardless of automated gates.

## MS-I1 — Locale switching (S1, S2)

1. Open the library; the switch in the header offers «Español», «English», and
   «Pseudo-RTL (ar-XB)».
2. Switch to English: headings, buttons, and reader controls render in English; the choice
   survives a reload.
3. Switch back to Spanish: every migrated surface returns to Spanish with no mixed leftovers.
4. Clear `rsvp.locale` and reload: the default (Spanish) returns.
5. Open a document in RSVP mode while in English: the frame counter, controls, and preference
   labels are English; the document's text and its language metadata are untouched (S2).

## MS-I2 — Pseudo-localization (S1, S4)

1. Select «Pseudo-RTL (ar-XB)»: every catalog string renders wrapped (`[[†…‡]]`) and accented —
   any raw Spanish or English string visible in the migrated surfaces is a hardcoded leftover.
2. The whole shell renders RTL while the pseudo-locale is active.
3. Switch away: the shell restores LTR and normal strings return.
4. With a document count of 1 and of 3, check the pseudo message still interpolates the count.

## MS-I3 — RTL visual review (S3)

1. Ingest a document whose language is Arabic (or edit a fixture's language tag to `ar`) and
   open it in the traditional reader: text, blockquote rule bar, and padding mirror to the
   right; the reader container carries `dir="rtl"`.
2. Open an RTL document in RSVP mode: the playback container is RTL; the pivot and frame layout
   stay legible.
3. Open a Spanish document: both readers render LTR — direction follows the content, never the
   UI locale.
4. Repeat step 1 at 400% zoom: no clipped or mirrored-off content.

## MS-I4 — Pluralization and mixed-script fixtures (S1, S6)

1. Load a library with 0, 1, 2, and 5 documents in English and Spanish: the plural forms select
   correctly ("1 document" vs "3 documents"; "1 documento" vs "3 documentos").
2. Ingest a document mixing Latin and Arabic script in one paragraph: the traditional reader
   renders both runs without reversing the Latin run; the RSVP reader presents each token
   without bidi garbling.
3. Check the sync status with 1 and with 3 pending mutations: the plural selection is correct
   in both locales.

## MS-I5 — Support levels are visible (S5)

1. Open a Spanish document in RSVP mode: the support line under the frame counter reads
   «Modelo lingüístico validado».
2. Open an English document: the line reads «Modelo lingüístico experimental».
3. Open a document in any other language (e.g. `de`, `ar`): the line honestly reads
   «Modelo lingüístico sin validación para este idioma» — and playback still works (the label
   never blocks).
