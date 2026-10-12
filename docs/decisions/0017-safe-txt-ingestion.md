# 0017 — Safe TXT ingestion: strict decoding, honest state, content-addressed dedup

- Status: accepted
- Date: 2026-10-11
- Deciders: RSVP maintainers
- Related: [ADR 0013](0013-job-lifecycle-and-idempotency.md), [ADR 0015](0015-canonical-content-model.md), [ADR 0016](0016-normalization-and-tokenization.md), `docs/architecture/PLAN_RSVP.md` (F2-03, Phase 1B), `odd/tasks/f2-03-safe-txt-ingestion.md`

## Context

F2-01 made every canonical node and token point at the immutable original bytes; F2-02 built the
deterministic text→canonical pipeline. F2-03 is the first package that puts a *side effect* behind
the job system: raw TXT enters storage through F1-03/F1-04, and ingestion must turn it into the
first canonical version — asynchronously, idempotently, and without ever corrupting text.

Four forces shaped the design:

1. **Charset guessing corrupts silently.** A probabilistic detector that guesses wrong produces
   plausible mojibake that no downstream check can catch. Only a *flagged* reversible fallback
   (Latin-1, byte-transparent) or a strict failure is honest.
2. **Crashes are the normal case, not the exception.** A worker can die between any two steps of
   claim → verify → decode → persist → mark-ready. Every interleaving must replay to the same
   outcome, including "persisted but never marked ready".
3. **Re-requests have two different meanings.** "The same bytes again" is a retry; "the same bytes
   under a corrected charset" is a *different pipeline run* that must produce the next version.
   An idempotency key that cannot tell these apart strands state or swallows corrections.
4. **Mutual exclusion does not live in the document state row.** The job's claim guard (one claim
   per job, ever) is the single-writer lock; the row records the pipeline's honest state.

## Decision

1. **The decode ladder is strict, total, and never silently corrupting** (`app/domain/ingestion.py`):
   BOM sniff (UTF-8/UTF-16) first; then the user-declared charset (small allowlist, stored on the
   processing row as the correction path), which fails *loudly* when it cannot decode — an explicit
   declaration is an instruction, not a guess; then strict UTF-8; then Latin-1, which is
   byte-transparent and flagged `fallback=True`. A wrong-but-decodable declaration wins and is
   reversible; that is the contract the user asked for.
2. **The processing row is the document's ingestion state machine**: `pending → processing →
   ready | failed`, with three transitions that make replay honest:
   - `pending → pending`: a re-request re-arms a pending row with a new declared charset;
   - `processing → processing`: a re-delivered job re-enters processing as a crash replay (the
     claim guard owns exclusion);
   - `ready → processing`: a re-delivered job may run against a ready state; the dedup decides
     whether it does anything.
   A `PROCESSING` row refuses new requests: one in-flight run per document.
3. **The idempotency key carries the declared charset** — `ingest:{document_id}:{sha256}:{charset or
   "auto"}`. The same bytes never enqueue twice; the same bytes under a corrected charset are a new
   job and produce the next version. Re-requesting bytes whose collapsed job ended in a terminal
   state (`dead`/`cancelled`) is refused with the correction path in the message — a collapsed
   terminal job can never be delivered again, and pretending to queue would strand `pending`
   forever. Already-ingested bytes under the same charset short-circuit: the request returns the
   existing job id and `ready` without touching state or the broker.
4. **Dedup is content-addressed, not hash-only.** A run skips persisting when the latest version
   has both the same `original_sha256` *and* identical canonical JSON output. Hash equality alone
   would wrongly skip a charset correction that happens to decode to the same text (correct to
   skip), while content equality keeps the contract exact: a retry can never duplicate nodes or
   tokens, and a decode that differs persists as version N+1.
5. **The TXT extractor is the pipeline behind a port.** `TextExtractor.extract(text) →
   PipelineResult`; `TxtExtractor` wraps `build_document_from_text` (F2-02). Future formats
   implement the same port; normalization/tokenization stay format-specific-free.
6. **Endpoints are owner-scoped and boring**: `POST /api/v1/documents/{id}/ingestion` (202, job
   pointer) and `GET /api/v1/documents/{id}/processing` (state read), same actor/tenant policy as
   uploads; the OpenAPI golden is regenerated with the package.
7. **Verification before decode**: declared content type must be the `text/plain` family, object
   size re-checked against the ingestion bound, stored SHA-256 compared to the streamed bytes.
   Malformed input lands in `failed` with a bounded, actionable `last_error`.

## Consequences

- No probabilistic charset detection anywhere in the system; every decode is provenance-honest
  (declared, sniffed, strict, or flagged fallback) and recorded on the processing row.
- A re-request with identical bytes and charset is a no-op, not a job; the API can answer
  idempotently without broker traffic.
- The state machine has more allowed transitions than a naive reading suggests, each pinned by a
  test and a docstring; the closed-vocabulary test refuses all others.
- Canonical version numbers stay contiguous per document; each ingestion of *changed content*
  (bytes or decoded text) is exactly one new version.

## Verification

- Hermetic: 22 tests over the ladder, transition vocabulary, request/run paths, dedup, correction
  path (`apps/api/tests/test_ingestion.py`).
- Container: 4 tests against real PostgreSQL with migrations 0001–0006 applied — full cycle to
  `ready`, duplicate execution never duplicates versions, encoding matrix round-trip, malformed
  input never creates state (`apps/api/tests/test_ingestion_container.py`, `make test-ingestion`).
