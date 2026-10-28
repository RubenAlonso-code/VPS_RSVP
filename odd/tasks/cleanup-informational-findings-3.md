# Cleanup — Informational Backlog Round 3 (open items from round 2 + F6-01 review)

Triage of every informational review finding still open. Identities live in their source docs;
this document classifies and batches them for processing. Round 2 (`cleanup-informational-findings-2.md`)
still holds the authoritative prose for its items (its §P3 items 23-27); the F6-01 findings are
transcribed in full in `odd/tasks/f6-01-pwa-shell-offline-downloads.md` (Log L3). Nothing here
re-opens a review.

**Count correction**: round 2's closure said "26 open". The accurate inventory is **24 open from
round 2** (F4-02×2, F4-03×3, F4-05×10, F4-04×7 fresh re-review, SG-2×2) — the prior count kept the
2 lost F4-04 originals alongside the 7 that superseded them. Plus 12 from the F6-01 review
(`review-f36293e9d8f7246f`, APPROVED, authority burned `consumed 5bf36409`). **36 open**, triaged
below: P1 9, P2 19, P3 8.

## Priority P1 — behavioral defects (fix first)

1. **`R3-offline-fallback-masks-server-errors`** (F6-01) `RsvpReader.tsx:216-248` — **fix**: the
   offline fallback triggers on any fetch failure, including 5xx while online, masking server
   errors as an offline state. Distinguish "no connectivity" from "server answered with an
   error"; show the server error when online.
   ✅ `2c89f4e` (+`ec1548d`) — classifyLoadFailure pins the decision by error shape; the
   fallback and the hint apply only to network-kind failures.
2. **`R3-logout-silent-failure` + `R3-remove-unhandled-rejection` + `R2-remove-silent`**
   (F6-01) `LogoutButton.tsx:15-26`, `DocumentLibrary.tsx:90-95` — **fix** (one batch): wipe/logout
   failures and remove-download failures vanish (unhandled rejections; the mark silently stays).
   Catch, surface with `role=alert`, keep the UI state consistent with what actually happened.
   ✅ `cd7165e` — logout stays on the page (the session was not cleared); the offline mark
   stays for a copy that is still there; the real reason renders under role=alert.
3. **`R3-wipe-deletes-foreign-caches`** (F6-01) `offline-store.ts:114-119` — **fix**: the wipe
   deletes every cache, including foreign ones the SW itself declares "not ours to manage".
   Delete only caches matching the SW's own prefix.
   ✅ `55a2823` — isOwnedCacheName lives in sw-core (decision tests) and the wipe filters
   through it.
4. **`R2-language-default`** (F6-01) `offline-download.ts:90-92` — **fix**: the download stores
   `language || "es"`; a content page served without language gets mislabeled as Spanish
   permanently offline. Propagate the absence honestly and let the reader treat it as unknown.
   ✅ `39a89c6` — the payload stores null; no default is ever invented.
5. **`R3-untyped-ocr-engine-errors`** (F4-05 ×2) `tesseract_ocr_engine.py:48-53` — **fix**: only
   TimeoutExpired/CalledProcessError/OSError are caught; any other engine failure escapes raw.
   Map engine failures to the typed `OcrUnavailable` family at the boundary.
   ✅ `a322289` — a final except Exception maps to OcrFailed naming the original error type.
6. **`R1-signature-freshness`** (SG-2) — **fix**: no virus-DB freshness check before scanning.
   Check the DB age at scan time against a configurable bound; on staleness follow the ADR 0027
   fail-closed posture (refuse or degrade explicitly, never scan silently with an old DB).
   ✅ `c544216` — scan() runs --version first; stale or unparseable databases refuse
   fail-closed via MalwareScanUnavailable (malware_signature_max_age_hours, default 48).

## Priority P2 — tests, robustness decisions, small refactors

7. **`R3-caps-untested`** (F4-04) `test_pdf_ingestion.py:96-115` — **fix** (test): no test
   exercises max_pages / max_total_chars caps. RED-first cap tests.
   ✅ `a4ad4e8` — RED-first cap tests (total-chars had none; teeth proven by mutation check)

8. **`R3-deadline-per-page-granularity`** (F4-04 `:107-131`) + **F4-05 deadline overrun ×2**
   (`pdf_extractor.py::_run_ocr_pass`) — **fix** (one family): the budget is only checked between
   pages; one huge page can overrun it. Decide the enforcement granularity (chunked checks) and
   test it.
   ✅ `63130db` — per-page (parser atomicity) and per-candidate granularity pinned at both sites + single-page deadline test; the OCR-side skip was already tested

9. **`R3-tsv-parsing-limits`** (F4-05 ×2) `tesseract_ocr_engine.py:106-135` — **fix**: TSV parse
   robustness, and zero-confidence words excluded from the mean at `:133` skew reported confidence
   upward. Pin the parse contract with tests; include (or explicitly record) excluded words.
   ✅ `e84c0f2` — every emitted word counts in the page mean (zero confidence included); parse contract pinned (12 columns, level 5, numeric confidence — violating rows drop whole)

10. **`R3-confidence-does-not-gate-merge`** (F4-05 ×2) `pdf_extractor.py` — **fix/decision**: OCR
    text replaces regardless of its confidence. Define the confidence gate (or record why the
    merge ignores it) with a test.
   ✅ `65857fa` — decision recorded: the replace-merge ignores confidence deliberately (candidate pages have no usable native fallback; confidence surfaces downstream via report.ocr_min_confidence), pinned by test

11. **`R2-duplicate-block-text`** (F4-04) `pdf_extractor.py:203-232` — **fix** (refactor):
    `block_text = " ".join(...)` computed twice per box (char-cap pass and layer-building pass).
   ✅ `075b117` — block text computed once, paired with its box strictly

12. **`R3-char-cap-excludes-separators`** (F4-04) `:201-215` — **fix or doc**: the cap counts
    block text only; the `\n` separators added to the layer are excluded from the total.
   ✅ `a4ad4e8` — decision: the cap counts block text only; layer separators are scaffolding — documented at the site and pinned through the public interface

13. **`R3-furniture-ocr-interaction`** (F4-04) `:198-201` — **fix/decision**: furniture filtering
    feeds candidate selection; a page whose kept text is only furniture becomes an OCR candidate.
   ✅ `075b117` — decision: furniture-only pages stay OCR candidates (furniture is a text-layer classification; the OCR pass bounds the cost) — recorded and pinned by test

14. **`R3-nested-table-degradation`** (F4-02) `docx_extractor.py:139-146` — **fix/decision**:
    nested-table rows silently degrade (cells join with " · "), cell structure lost with no
    record. Decide the surface (marker in the node text or metadata) and pin with a test.
   ✅ `743207f` — nested rows keep degrading by design but each one increments report.nested_table_rows_degraded (additive, threaded through build_document_from_blocks)

15. **`R3-broken-chapter-silent`** (F4-03) `epub_extractor.py:326-332` — **fix**: a broken chapter
    (InvalidValue) is silently appended to `unsupported` and the book continues; partial content
    is only visible in the unsupported list. Surface it as a distinct outcome.
   ✅ `0ea9909` — refused chapters count in report.broken_chapters instead of vanishing into unsupported

16. **`R2-endrow-convention-duplication`** (F4-03) `epub_extractor.py:236-242` — **fix**
    (refactor): `_end_row` duplicates the DOCX nested-table convention verbatim; extract the
    shared helper.
   ✅ `8a0ceb7` — end_table_row in app/adapters/table_rows.py owns the shared convention; no behavior change (63 tests green)

17. **`R2-anchor-duplication`** (F6-01) `RsvpReader.tsx:233-247` — **fix** (refactor): the
    anchor-restoration logic (version match + nodeToFrameIndex + setStartFrame) is duplicated
    between the network and offline paths.
   ✅ `1822c31` — restoreAnchor owns the F3-05 anchor restoration for both load paths

18. **`R2-opaque-logout-arg` + `R3-logout-empty-arg`** (F6-01) `LogoutButton.tsx:19-20` — **fix**
    (tiny): `logout("")` passes an opaque empty base URL; pass `API_BASE_URL`.
   ✅ `1822c31` — logout(API_BASE_URL): the same-origin base named instead of an opaque empty string

19. **`R3-download-partial-silent`** (F6-01) `offline-download.ts:36-42` — **fix**: a failure
    mid-cursor-walk propagates but the library shows a generic message; distinguish the cause.
   ✅ `6145d87` — mid-walk content failures wrap in ContentWalkError (MaxContentPagesError passes through unwrapped) and DocumentLibrary surfaces its message

20. **`R3-rescan-on-retry`** (SG-2) — **fix/decision**: the scan runs before the dedup
    confirmation, so retries rescan. Reorder (scan after confirmation) or make the scan idempotent
    per upload.
   ✅ `193ad33` — bytes already persisted (same original_sha256) skip the rescan on a crash replay; fresh bytes always scan (ADR 0027 D4 unchanged)

21. **`R2-offline-hint-condition`** (F6-01) `RsvpReader.tsx:252-257` — **fix** (refactor, small):
    the offline guidance suffix is appended on a payload-presence condition that is easy to
    misread; name it.

## Priority P3 — docs and accepts
   ✅ `1822c31` — the offline guidance condition is named: offlineWithoutStoredCopy

22. **`R3-doctype-message-precision`** (F4-02) `docx_extractor.py:80-84` — **doc**: DOCTYPE
    refusal via raw byte-scan is fine as a gate; the finding was about the message's precision.
   ✅ `5e57be5` — the conservative pre-parse byte-scan keeps its posture; the message now says what was seen (a DOCTYPE byte sequence) instead of "declares"

23. **`R3-test-inline-imports`** (F4-03) `test_epub_ingestion.py:44-52` — **accept/doc**: long
    inline import block instead of shared helpers; style-level.
   ✅ `e0e2f12` — accepted: each integration test file stays self-contained; the choice is recorded at the import block with the extract-only-if-duplicated rule

24. **`R3-cid-floor-calibration-notes`** (F4-05 ×2) `pdf_extractor.py:49` — **doc**: document the
    garbage-fraction floor calibration rationale at the site.
   ✅ `f558949` — the numeric calibration (garbage ~1.0, stray glyph ~0.08, floor 0.5) now lives in ADR 0025 D5 too; cid_fraction's docstring points at the constant's rationale

25. **`R2-cid-literal-count`** (F4-04) `:117-119` — **fix** (refactor, small): the cid-marker
    count derives from literal occurrences in the stripped line text inside the layout walk.
   ✅ `d2d5946` — the count derives from the stripped line text (the layer's own text) via _count_cid_rendering; pdfminer's trailing newline no longer inflates usable_chars

26. **`R2-deadline-scope`** (F4-04) `:70-74` — **doc/refactor**: the extraction deadline's
    ownership/scope is unclear at the `_Page`/`_collect_pages` boundary; name the owner.
   ✅ `19e52bf` — ownership named at both sites: extract computes the one container-wide budget; _collect_pages only enforces it at page boundaries; _Page records none

27. **`R3-offline-version-anchor`** (F6-01) `TraditionalReader.tsx:86-99` — **doc/decision**: the
    offline render leaves versionId null, so `?at=` anchors cannot pin a version offline; either
    document the limitation or store the version with the payload.

## Log

- **L1** (2026-10-19) — "Continua con el punto 2" (estado del proyecto, backlog de F6-02).
  Verified already closed end-to-end: commits `53ad65e`, `5c6813b`, `3ad9d18` on main, pushed;
  closure recorded in `cleanup-informational-findings-4.md` L2 and this doc's L5. Only residual
  doc hygiene fixed here: the ten checkboxes above were left unchecked after L5 — flipped to
  `[x]` with no content change. This document is
  the round-3 triage: 36 open informational findings (24 from round 2 + 12 from the F6-01 review),
  batched P1 (9), P2 (19), P3 (8). Count correction vs round 2's "26" recorded in the header.
  Processing follows the round-1 pattern: small batches, RED-first where behavior changes, gates,
  one work-unit commit per batch.
- **L2** (2026-10-19) — "P1": user picked P1. All six P1 fixes processed on
  `feature/cleanup-round3-p1`, each RED-first: `2c89f4e` offline-vs-HTTP fallback (`ec1548d`
  re-classifies by error shape after RsvpReader's partial api mock exposed an instanceof
  coupling), `cd7165e` visible logout/removal failures, `55a2823` owned-caches-only wipe,
  `39a89c6` honest absent language, `a322289` typed OCR engine failures, `c544216` signature
  freshness gate. Gates: API 775 passed / 44 skipped, web 86 passed (13 files), `make ci` green
  (`7158caf` autofix of import order/formatting). Next: P2 (19 findings) or F6-02.

## F6-02 native-review advisories (2026-10-19) — 10 open

From native review `review-598eb7e31491e027` (APPROVED, medium; authority burned). Non-blocking
by the closure record; full reviewer prose is in the native store revision `sha256:eb7316f0…`,
so triage starts from the locations below. None blocks the merge.

- [x] R1-001 — risk, WARNING — `apps/web/lib/sync-store.ts:84-107`
- [x] R1-002 — risk, SUGGESTION — `apps/web/lib/use-sync-loop.ts:24-37`
- [x] R1-003 — risk, SUGGESTION — `apps/web/lib/sync-store.ts:104-113`
- [x] R2-best-cast — readability, SUGGESTION — `apps/web/lib/sync-policies.ts:70`
- [x] R2-discard-confirm-name — readability, WARNING — `apps/web/lib/use-sync-loop.ts:71-77`
- [x] R2-event-csrf-asymmetry — readability, SUGGESTION — `apps/web/lib/use-sync-loop.ts:32-47`
- [x] R3-002 — reliability, WARNING — `apps/web/lib/use-sync-loop.ts:24-32`
- [x] R3-003 — reliability, WARNING — `apps/web/features/rsvp/RsvpReader.tsx:298-310`
- [x] R3-004 — reliability, WARNING — `apps/web/lib/sync-store.ts:106-114`
- [x] R3-005 — reliability, WARNING — `apps/web/lib/use-sync-loop.ts:24-28`

(R3-001, reliability CRITICAL at `lib/sync-store.ts:71-96`, was refuted by the refuter and is
not an open item. Count: 27 + 10 = **37 open**.)
- **L3** (2026-10-19) — "P2": user picked P2. All nineteen P2 findings (items 7-21) processed on
  `feature/cleanup-round3-p2`, each behavior change RED-first: caps tests + separator-accounting
  decision (`a4ad4e8`), deadline granularity pinned (`63130db`), block-text refactor + furniture
  decision (`075b117`), TSV confidence mean + parse contract (`e84c0f2`), replace-merge confidence
  decision (`65857fa`), nested-table report count (`743207f`), broken-chapter outcome + shared row
  helper (`0ea9909`, `8a0ceb7`), web refactors (`1822c31`), download walk phase (`6145d87`),
  crash-replay rescan skip (`193ad33`). Gates: `make ci` green (`5d6d9f5` autofix of test
  formatting). Count: 36 - 9 (P1) - 19 (P2) = **8 open from round 3** (P3), plus the 10 F6-02
  advisories = **18 open**.
   ✅ `f0e9c36` — fixed rather than documented: the payload carries version_id, the validator normalizes pre-field payloads to null, and TraditionalReader's offline fallback pins anchors against it
- **L4** (2026-10-19) — "P3": user picked P3. All eight P3 findings (items 22-27; finding 24
  counted twice) processed on `feature/cleanup-round3-p3`: two docs on the PDF extractor
  (`f558949`, `19e52bf`), one on the DOCX message (`5e57be5`), one accepted-and-recorded test
  style (`e0e2f12`), one small refactor of the cid count (`d2d5946`), and one real fix — offline
  payloads now carry version_id so `?at=` anchors pin offline (`f0e9c36`). Gates: `make ci`
  green. Count: 18 - 8 = **10 open** (the F6-02 native-review advisories only).
- **L5** (2026-10-19) — "F6-02 Los 10 avisos": the ten F6-02 advisories closed in
  `cleanup-informational-findings-4.md` (commits `53ad65e`, `5c6813b`, `3ad9d18`).
  Count: 10 - 10 = **0 open** — the informational backlog is empty.

