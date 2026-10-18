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

## Priority P3 — descriptions live in the review logs (triage at processing time)

23. F4-02 `R3-001/002/003` (`docx_extractor.py:139-146`, `archive_safety.py:67-84` WARNING,
    `docx_extractor.py:80-84`).
24. F4-03 `R3-001/002/003` (`epub_extractor.py:326-332` WARNING, `:236-242`,
    `test_epub_ingestion.py:44-52`).
25. F4-05 ×10 (prose summary, review `review-b341410726b8029a`): tesseract TSV parsing limits,
    soft deadline overrun between pages, untyped engine errors outside the `OcrUnavailable`
    family, confidence not gating the merge, cid-floor calibration notes.
26. F4-04 ×2 (review `review-7c97fce10d5eafdb`; the two CRITICAL findings were corrected
    in-package — the informational remainder is in its review log).
27. SG-2 ×2 (malware-scan review; recorded without ids in the task docs).

## Log

- **L1** (2026-10-18) — "Tarea 1": user chose to work the backlog. This document is the triage;
  processing happens in small batches by priority, each with RED-first tests, gates, and a
  work-unit commit.
