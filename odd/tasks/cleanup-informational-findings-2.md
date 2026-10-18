# Cleanup — Accumulated Informational Review Findings (F4-01..F5-06 + SG-2)

Feature: triage the 41 informational findings the F4/F5 native reviews parked as follow-up backlog.
Each finding's identity is the review's finding id recorded in its task doc; nothing here re-opens
a review. Classification per item: **fix** (with its mechanism), **doc** (behavior deliberate,
documentation wrong), or **accept** (recorded with the reason).

Provenance per source (counts as recorded in each task doc's closure log): F4-01×5, F4-02×5,
F4-03×3, F4-04×2 (the two CRITICAL findings were corrected in-package), F4-05×10 (recorded as a
prose summary in its L4), F4-06×4, SG-2×2, F5-01×3, F5-02×2, F5-03×2, F5-04×2, F5-06×2.

## Priority P1 — behavioral defects (fix first)

1. ~~`R1-unbounded-export-jobs` (F5-06)~~ — **fixed** in `0ebd0ec`: `request_export` refuses a
   second pending export per user (409 `ExportAlreadyInFlight`); terminal rows admit a new one.
2. ~~`R3-failed-export-retry-noop` (F5-06)~~ — **fixed** in `0ebd0ec`: only terminal successes
   (ready, purged) no-op on redelivery; a failed row re-runs.
3. ~~`R3-skip-overwrites-active-profile` (F5-01)~~ — **fixed** in `ed6240f`: a skip refuses while
   an active profile exists (422); reset remains the explicit deletion path.
4. ~~`R3-language-edit-skips-guardrail` (F5-03)~~ — **fixed** in `ae7f9c8`: a language edit
   re-checks the retained target against the new scope's calibration; the guard runs once with
   the effective values.
5. ~~`R3-attempt-lacks-question-version` (F5-02)~~ — **fixed** in `1b6b352`: attempts carry
   `question_version` (nullable for old rows, migration 0014); the API view exposes it.
6. ~~`R1-deadline-read-loop` (F4-02)~~ — **fixed** in `ba41277`: the per-chunk loop re-enforces
   the wall-clock deadline.
7. ~~`R1-encrypted-open-runtime-error` (F4-02)~~ — **fixed** in `ba41277`: zipfile's encrypted
   RuntimeError maps to the typed `ArchiveRejected` naming the entry.
8. ~~`R1-preview-memory` (F4-06)~~ — **fixed** in `68c2e02`: one streaming pass retains only the
   chunks overlapping the span; the whole original is never materialized.
9. ~~`R1-preview-digest` (F4-06)~~ — **fixed** in `68c2e02`: the same pass re-verifies the
   recorded sha256 incrementally and refuses a mismatch before serving.
10. ~~`R3-assert-in-production-router` (F4-01)~~ — **fixed** in `832b153`: both routers check the
    extractor's output explicitly (typed `InvalidValue`); the production assert is gone.

## Priority P2 — tests, small refactors, docs

11. `R3-html-token-provenance-unproved` (F4-01) — **fix** (test): prove HTML token provenance.
    ✅ `465e9eb` — provenance test pins the markdown-golden contract for html (node spans
    reproduce original_text; token spans carve their source bytes; entity tokens point at the
    entity bytes they stand for).
12. `R3-weak-html-structure-assertion` (F4-01) — **fix** (test): strengthen the structure assertion.
    ✅ `465e9eb` — exact node types, tautology removed.
13. `R3-walker-vs-sanitizer-divergence` (F4-01) — **fix**: unify the HTML walker with the
    sanitizer's rules (or pin the divergence with a test).
    ✅ `465e9eb` — pinned: `_BLOCK_TAGS ⊆ _SANITIZE_TAGS`.
14. `R3-endtag-width-drift` (F4-01) — **fix**: end-tag width drift in `html_extractor.py`.
    ✅ `465e9eb` — handle_endtag scans the original bytes for the real tag end.
15. `R2-correction-tail-duplication` (F4-06) — **fix**: extract the persistence tail duplicated
    from `run_ingestion`.
    ✅ `9c11e0d` — shared `_persist_or_confirm`; no behavior change.
16. `R2-trial-view-duplication` (F5-01) — **fix**: deduplicate the trial view construction.
    ✅ — `_trial_view` builds the single mapping for _run_view and submit_trial.
17. `R2-redundant-comprehension-override` (F5-04) — **fix**: remove the redundant override.
    ✅ — _metric over `scored` is the single source; override deleted.
18. `R2-get-run-docstring` (F5-01) — **doc**: fix the `get_run` docstring.
    ✅ — sentence repaired.
19. `R2-test-helper-annotation` (F5-02) — **doc**: correct the test helper's annotation.
    ✅ `ffc4464` — `_attempt` returns httpx.Response; the type: ignore is gone.
20. ~~`R2-double-guardrail-on-language-and-target` (F5-03)~~ — **fixed** in `ae7f9c8` (by the
    same refactor as item 4): the guard now runs once with the effective values, so the double
    validation no longer exists.
21. `R3-language-pinned-to-version-1` (F5-04) — **doc**: insights language resolves from canonical
    version 1 by design (ADR 0031); document at the site.
    ✅ `ffc4464` — site comment on _language_of.
22. `R3-language-registry-gap` (F4-06) — **fix/doc**: shape-valid language missing from the
    registry; close the gap or document the closed set.
    ✅ `d13493c` — gap closed: the gate uses the canonical shape contract (check_language_shape);
    grandfathered tags like i-klingon accepted. RED observed (422 → 202).

## Priority P3 — descriptions recovered (2026-10-19): review logs are gone (burned lineages
## vanish from the inventory; no artifacts on disk), so these were recovered from Engram session
## memories where they exist and reconstructed from the cited code sites otherwise.

23. F4-02 `R3-001/002/003`:
    - `R3-001` (WARNING) `docx_extractor.py:139-146` — nested-table rows silently degrade
      ("return" at depth != 1, DOCX-convention comment): cell structure is lost with no record;
      cells join with " · " into a plain paragraph. **Reconstructed; P2-class** (behavior choice
      on how nested tables surface).
    - `R3-002` (WARNING) `archive_safety.py:67-84` — read() loop re-enforcement. **Already
      resolved by P1 `ba41277`** (per-chunk deadline, typed encrypted-entry error; the code now
      cites "cleanup P1 item 6/7"). No remainder identified.
    - `R3-003` (SUGGESTION) `docx_extractor.py:80-84` — DOCTYPE refusal via raw byte-scan before
      iterparse; fine as a gate, the suggestion was likely style/precision of the message.
      **Reconstructed; P3-doc-class.**
24. F4-03 `R3-001/002/003`:
    - `R3-001` (WARNING) `epub_extractor.py:326-332` — a broken chapter (InvalidValue) is
      silently appended to `unsupported` and the book continues: partial content is only visible
      in the unsupported list, never surfaced as a distinct user-facing outcome.
      **Reconstructed; P2-class.**
    - `R3-002` (SUGGESTION) `epub_extractor.py:236-242` — `_end_row` duplicates the DOCX
      nested-table convention verbatim across the two extractors.
      **Reconstructed; P2-refactor-class.**
    - `R3-003` (SUGGESTION) `test_epub_ingestion.py:44-52` — long inline import block instead of
      shared helpers. **Reconstructed; P3-doc-class.**
25. F4-05 ×10 (review `review-b341410726b8029a`): the full per-finding text is gone; memory 76
    preserves the themes, mapped to sites:
    - ×2 TSV parsing limits (`tesseract_ocr_engine.py:106-135`; zero-confidence words are
      excluded from the mean at :133, skewing the reported confidence upward).
    - ×2 soft deadline overrun between pages (`pdf_extractor.py::_run_ocr_pass` — the budget is
      checked between pages, not mid-page).
    - ×2 untyped engine errors outside the `OcrUnavailable` family (`tesseract_ocr_engine.py
      :48-53` catches TimeoutExpired/CalledProcessError/OSError only; anything else escapes).
    - ×2 confidence does not gate the replace-merge (`pdf_extractor.py` uses the OCR text
      regardless of its confidence value).
    - ×2 cid-floor calibration notes (`pdf_extractor.py:49` garbage-fraction floor).
    **Reconstructed; mixed P2 (typed errors, deadline) / P3 (calibration docs).**
26. F4-04 ×2 (review `review-7c97fce10d5eafdb`): the original two informational findings were
    never transcribed and the burned lineage left no log. **Resolved by a fresh native re-review
    of the exact F4-04 candidate** (worktree at `c19a27a`, committed-only base `60f5466`, lenses
    readability + reliability, tier medium): `review-dd5205e60067db50` APPROVED, authority burned
    (`consumed 92b71ce5`), no correction offered. The fresh inventory of 7 informational findings
    supersedes the two lost ones:
    - `R2-cid-literal-count` (SUGGESTION, `pdf_extractor.py:117-119`) — the cid-marker count is
      derived from literal occurrences in the stripped line text inside the layout walk.
    - `R2-deadline-scope` (SUGGESTION, `:70-74`) — the extraction deadline's ownership/scope is
      unclear at the `_Page`/`_collect_pages` boundary.
    - `R2-duplicate-block-text` (WARNING, `:203-232`) — `block_text = " ".join(...)` is computed
      twice per box (char-cap pass and layer-building pass).
    - `R3-caps-untested` (WARNING, `test_pdf_ingestion.py:96-115`) — no test exercises the
      max_pages / max_total_chars caps.
    - `R3-char-cap-excludes-separators` (SUGGESTION, `:201-215`) — the char cap counts block text
      only; the `\n` separators added to the layer are excluded from the total.
    - `R3-deadline-per-page-granularity` (WARNING, `:107-131`) — the deadline is re-checked only
      between pages; one huge page can overrun it.
    - `R3-furniture-ocr-interaction` (SUGGESTION, `:198-201`) — furniture filtering feeds candidate
      selection: a page whose kept text is only furniture becomes an OCR candidate.
27. SG-2 ×2 (malware-scan review; **recovered verbatim from memory 78**):
    - `R1-signature-freshness` — no virus-DB freshness check before scanning.
    - `R3-rescan-on-retry` — the scan runs before the dedup confirmation, so retries rescan.

## Log

- **L1** (2026-10-18) — "Tarea 1": user chose to work the backlog. This document is the triage;
  processing happens in small batches by priority, each with RED-first tests, gates, and a
  work-unit commit.
- **L2** (2026-10-19) — "recuperamos descripciones p3": the native review logs are gone (burned
  lineages vanish from the inventory; `~/.gentle-ai` holds no review artifacts), so recovery used
  Engram session memories (verbatim for SG-2) plus reconstruction from the cited code sites for
  F4-02/F4-03/F4-05. F4-04's two informational findings were never transcribed and are
  unrecoverable without a fresh module review. F4-02 `R3-002` was found already resolved by P1
  `ba41277`. Classification recorded inline per item.
- **L3** (2026-10-19) — "F4-04": fresh native re-review of the exact F4-04 candidate
  (`review-dd5205e60067db50`, worktree at `c19a27a`, committed-only base `60f5466`, readability +
  reliability): APPROVED with 7 informational findings recorded under item 26; authority burned
  (`consumed 92b71ce5`); no merge (review never authorizes delivery; the candidate is already on
  main). Supersedes the two lost findings. Backlog grew 19 → 26 informational items (item 23's
  F4-02 R3-002 already resolved by P1).

