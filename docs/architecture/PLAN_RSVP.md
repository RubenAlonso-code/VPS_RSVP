# RSVP Platform Implementation Plan

This document turns the architecture in [README.md](./README.md) into an executable build sequence. The plan deliberately delivers a **usable end-to-end reading slice before AI, OCR, training optimization, or adaptive pacing**. The target remains a modular monolith with Celery workers: Next.js PWA, FastAPI, PostgreSQL, Redis, S3-compatible storage (MinIO locally), canonical structured content, deterministic local RSVP playback, and optional provider-neutral AI.

## Execution summary

### Build order

1. Establish the repository, contracts, local stack, quality gates, and tenant-safe identity.
2. Build the first vertical slice: TXT upload → safe storage → Celery processing → canonical content → traditional reader → fixed RSVP/ORP → position sync → deletion.
3. Expand ingestion formats and harden source traceability, OCR, queues, and failure recovery.
4. Add measurement: sessions, events, calibration, assessments, training, and statistics.
5. Add offline use, accessibility, localization, security, observability, deployment, and recovery.
6. Add the provider-neutral AI gateway, grounded enrichment, flashcards, then bounded adaptation.
7. Validate scale, reliability, privacy, and pilot operations before production exposure.

### Critical path

`contracts → tenant/auth boundary → migrations → object storage → async jobs → canonical model → TXT ingestion → traditional reader → fixed RSVP → session/position sync → deletion → first vertical-slice gate`

Everything after that path must preserve three invariants:

- Core reading works with `MODEL_MODE=disabled`.
- Every displayed token can resolve to canonical content and, where available, its source span.
- Adaptation is bounded, versioned, explainable, reversible, and optional.

### How to use this plan

- Treat each `F*-*` work package as an issue-ready unit.
- Work in dependency order; do not start a package until its prerequisites and gate are satisfied.
- Keep each pull request focused on one coherent behavior. About **400 authored changed lines** is an advisory review-budget heuristic, not a hard cap. Never omit tests or split one atomic behavior merely to fit it.
- Check a box only after its acceptance criteria and listed verification have been observed.
- Record deviations as an architecture decision; update this plan and [README.md](./README.md) together when a foundational decision changes.

## Status legend

| Marker | Meaning |
| --- | --- |
| `[ ]` | Planned; not started |
| `[~]` | In progress; use only while actively owned |
| `[x]` | Complete with recorded verification evidence |
| `[!]` | Blocked; blocker and owner recorded |

All packages in this initial plan are intentionally `[ ]`.

## Architecture guardrails

| Boundary | Required decision |
| --- | --- |
| Application shape | Modular monolith for web/API domains, with isolated Celery workers for long-running work |
| Web | Next.js PWA, React, TypeScript, Tailwind, Zustand, TanStack Query |
| API | FastAPI, Pydantic, versioned REST; SSE for one-way progress; WebSocket only when bidirectional latency requires it |
| Data | PostgreSQL for relational state and versioned JSONB; Redis for broker, coordination, rate limits, and transient state |
| Files | S3-compatible private object storage; MinIO for local development |
| Content | Versioned canonical nodes/tokens/source spans; retain originals and confidence for lossy transforms |
| Playback | Timing plan computed deterministically; local Web Worker schedules presentation; never stream one word at a time |
| AI | Optional, asynchronous, provider-neutral gateway with policy, budgets, provenance, citations, and quality states |
| Adaptation | Small bounded steps, evidence thresholds, cooldowns, explanation, undo, fixed-speed escape hatch |
| Security | Server-side authorization on every resource, event topic, background job, and signed object operation |

## Vertical slices

| Slice | User-observable outcome | Included packages | Explicitly excluded |
| --- | --- | --- | --- |
| **VS1 — Trustworthy reading** | A user signs in, uploads TXT, sees processing, reads in traditional or fixed RSVP mode, switches without losing position, resumes, and deletes the document | F0-01..F3-06 | AI, OCR, adaptation, flashcards, advanced analytics |
| **VS2 — Format-complete ingestion** | The same experience works for Markdown, sanitized HTML, text PDF, DOCX, EPUB, and scanned PDF fallback with visible quality | F4-01..F4-06 | Generative enrichment |
| **VS3 — Measured training** | A user calibrates, follows a plan, answers grounded questions, and sees transparent statistics | F5-01..F5-06 | Automatic speed optimization |
| **VS4 — Resilient inclusive use** | Reading works accessibly, in supported locales, with explicit offline downloads and reliable sync | F6-01..F6-04 | Offline OCR/LLM unless a local runtime exists |
| **VS5 — Governed AI learning** | A policy-authorized user requests cited enrichment and accepts source-linked flashcards | F7-01..F7-04 | AI as a prerequisite for reading |
| **VS6 — Bounded adaptive reading** | A user opts into explainable adaptive pacing, can undo changes, and can return to fixed mode | F8-01..F8-03 | Unbounded or opaque optimization |
| **VS7 — Pilot readiness** | Operators can deploy, observe, restore, roll back, and run a controlled pilot | F9-01..F9-05 | Unsupported scale or learning claims |

## Dependency graph

```mermaid
flowchart TD
    F0[Phase 0: Foundation] --> F1[Phase 1A: Platform core]
    F1 --> F2[Phase 1B: Canonical ingestion]
    F2 --> F3[Phase 1C: Readers and position sync]
    F3 --> G1{Gate: VS1 usable without AI}
    G1 --> F4[Phase 2: Full ingestion and OCR]
    G1 --> F5[Phase 3: Training and measurement]
    F3 --> F6[Phase 4: Offline, accessibility, localization]
    F4 --> F7[Phase 5: Governed AI enrichment]
    F5 --> F7
    F5 --> F8[Phase 6: Adaptive RSVP]
    F7 --> F8
    F4 --> F9[Phase 7: Production hardening]
    F5 --> F9
    F6 --> F9
    F8 --> F9
    F9 --> GP{Gate: Production pilot ready}
```

## Cross-cutting implementation orders

### Data migration order

1. Tenant, user, session/credential, consent, and audit foundations.
2. Documents, immutable versions, upload records, object references, and ingestion jobs.
3. Canonical content nodes, source spans, tokens, schema versions, and integrity constraints.
4. Reading sessions, positions, append-only events, client IDs, and sequence constraints.
5. Calibration profiles, questions, attempts, training plans, and aggregate tables.
6. Enrichment artifacts, citations, provider/model usage, feedback, and quality state.
7. Review items and scheduler state.
8. Adaptation policy versions, decisions, explanations, reversals, and experiment assignment.
9. Partition or archive high-volume event tables only after measured need.

For large production changes, use **expand → backfill → validate → constrain → contract**. Every migration must work on an empty database and a recent production-shaped snapshot; irreversible steps require a written rationale and restore path.

### API contract order

1. Shared error envelope, request ID, pagination, idempotency, optimistic concurrency, and authorization semantics.
2. Identity/session and tenant-scoped library contracts.
3. Upload creation/completion, document state, job progress, canonical content ranges, retry, and deletion.
4. Reading session, timing plan, position, event-batch, and mode-switch contracts.
5. Calibration, question, assessment, training, review, and insight contracts.
6. Offline mutation envelopes and conflict payloads.
7. Enrichment request/result/provenance/feedback contracts.
8. Adaptation policy, decision explanation, undo, and fixed-mode contracts.

Generate clients only from reviewed OpenAPI. Contract changes land before or with consumers, never after them.

### Testing order

1. Pure domain unit tests and property tests.
2. Adapter contract tests using synthetic fixtures.
3. PostgreSQL/Redis/MinIO/Celery integration tests.
4. API authorization and idempotency tests.
5. Browser component and Web Worker timing tests.
6. End-to-end vertical-slice tests.
7. Accessibility, security, load, failure-injection, backup/restore, and rollback exercises.

### Fixture strategy

- Keep only synthetic, generated, or redistributable fixtures in `packages/test-fixtures/`.
- Give every format: minimal, representative, multilingual, malformed, oversized-policy, and adversarial cases.
- Version canonical golden outputs. A golden change is reviewed as behavior, never auto-accepted.
- Include stable source-span assertions and round-trip token-to-source properties.
- Include image-only, mixed text/image, multi-column, repeated-header, and low-confidence PDF pages.
- Never use real user documents, credentials, production analytics, or copied proprietary corpora.

### Security gates

| Gate | Must pass before |
| --- | --- |
| SG-1: auth/tenant isolation, secure cookies, CSRF, stable non-enumerating errors | Any multi-user vertical slice |
| SG-2: streaming quarantine, type/signature validation, malware scan integration, archive limits | DOCX/EPUB/PDF processing |
| SG-3: parser/OCR sandbox, read-only filesystem, resource limits, restricted network | OCR or untrusted complex documents |
| SG-4: sanitization and CSP; no active content or uncontrolled remote fetch | HTML/Markdown rendering |
| SG-5: provider privacy consent, prompt-injection boundaries, budgets, redaction, provenance | Any cloud AI call |
| SG-6: export/delete/retention, encrypted backups, restore exercise, audit review | Production pilot |

---

# Phase 0 — Foundation and engineering system

**Milestone outcome:** contributors can start, validate, and change the modular monolith safely with reproducible local infrastructure and reviewed contracts.

## [ ] F0-01 — Bootstrap repository and module boundaries

- **Objective:** Create the monorepo skeleton described in [README.md](./README.md) without prematurely splitting deployable services.
- **Prerequisites:** Architecture guardrails accepted.
- **Steps:**
  1. Create `apps/web`, `apps/api`, `packages/contracts`, `packages/rsvp-engine`, `packages/design-system`, `packages/test-fixtures`, `services`, `infra`, `docs`, and `scripts`.
  2. Define dependency rules: domain → ports; adapters → domain/application; transports → application.
  3. Add architecture decision records for modular monolith, Celery, canonical content, and local playback.
  4. Add ownership metadata and contributor commands.
- **Deliverables:** Repository skeleton, dependency rules, initial ADRs, contribution entrypoint.
- **Acceptance criteria:** A clean checkout exposes one documented path to install, run, test, and validate boundaries; domain packages do not import HTTP, ORM, Celery, or provider SDKs.
- **Verification:** Repository-tree check; dependency-boundary test; documentation link check.
- **Risks/notes:** Empty abstractions create noise. Add interfaces only where a current adapter boundary exists.

## [ ] F0-02 — Establish local Docker Compose environment

- **Objective:** Run web, API, worker, PostgreSQL, Redis, MinIO, and reverse proxy locally from placeholders-only configuration.
- **Prerequisites:** F0-01.
- **Steps:** Define health checks, named volumes, private networks, startup dependencies, MinIO bucket bootstrap, and `.env.example`; ensure secrets are generated locally and never committed.
- **Deliverables:** `compose.yaml`, local overlays, container build files, bootstrap/health commands.
- **Acceptance criteria:** The stack starts from a clean machine, health checks identify failing dependencies, and core services restart without data loss.
- **Verification:** Proposed commands: `make bootstrap`, `make up`, `make health`, `make down`.
- **Risks/notes:** Do not treat Compose startup order as readiness; health checks and retrying clients are required.

## [ ] F0-03 — Create shared API-contract workflow

- **Objective:** Make FastAPI OpenAPI the reviewed source for typed web clients and event schemas.
- **Prerequisites:** F0-01.
- **Steps:** Define versioning, error envelopes, opaque IDs, cursors, `Idempotency-Key`, `ETag`/`If-Match`, request IDs, and schema generation/checks.
- **Deliverables:** Contract package, client generation command, compatibility check in CI.
- **Acceptance criteria:** Generated output is reproducible; a breaking contract change fails CI unless explicitly versioned.
- **Verification:** Golden OpenAPI comparison; API/client compile test; error-envelope contract tests.
- **Risks/notes:** Never hand-edit generated clients. Avoid exposing database or queue internals.

## [ ] F0-04 — Configure developer tooling and CI

- **Objective:** Make formatting, linting, typing, unit tests, contract tests, image/dependency scans, and secret detection consistent.
- **Prerequisites:** F0-01, F0-03.
- **Steps:** Pin tools; configure Python and TypeScript checks; add deterministic test commands; cache dependencies safely; publish test artifacts without source document contents.
- **Deliverables:** CI workflows, pre-commit hooks where appropriate, `make lint`, `make typecheck`, `make test`.
- **Acceptance criteria:** CI runs from a clean checkout; failures are actionable; generated-code drift and accidental secrets are rejected.
- **Verification:** Intentionally introduce and then remove one lint, contract-drift, and fake-secret failure.
- **Risks/notes:** Keep local and CI commands equivalent. Do not make hooks mutate files after review candidate creation.

## [ ] F0-05 — Establish test fixtures and quality conventions

- **Objective:** Provide safe fixtures and a consistent test vocabulary before parsers and readers are built.
- **Prerequisites:** F0-01.
- **Steps:** Create fixture manifests, provenance fields, canonical golden format, adversarial taxonomy, builders, and review rules for golden updates.
- **Deliverables:** Fixture package, sample TXT/Markdown/HTML, fixture manifest schema, golden-review guide.
- **Acceptance criteria:** Every fixture has provenance and expected policy outcome; no real/private data is present.
- **Verification:** Fixture inventory test; license/provenance field validation; secret and PII scans.
- **Risks/notes:** Binary fixtures can bloat history; keep them minimal and document any external generation recipe.

### Phase 0 exit criteria

- [ ] Clean bootstrap and health check are reproducible.
- [ ] Contract generation and compatibility checks pass.
- [ ] Boundary tests prevent framework leakage into domain code.
- [ ] CI rejects lint, type, test, secret, and dependency-policy failures.

---

# Phase 1A — Platform core: identity, data, storage, and jobs

**Milestone outcome:** a tenant-safe user can create a document upload whose bytes and processing lifecycle are managed reliably.

## [x] F1-01 — Implement identity, sessions, authorization, and tenant boundary

- **Objective:** Establish the security boundary before user-owned resources exist.
- **Prerequisites:** F0-03, F0-04.
- **Steps:** Implement account/session flow, secure cookies, CSRF where applicable, tenant/user context, consent versions, role/policy checks, and non-enumerating authorization failures.
- **Deliverables:** Identity module, authorization policy port, auth endpoints, tenant-aware test helpers.
- **Acceptance criteria:** Every resource handler requires resolved actor and tenant context; cross-tenant requests return indistinguishable safe failures.
- **Verification:** Unit policy matrix; API tests across REST and SSE topics; session expiry/revocation tests.
- **Risks/notes:** Do not rely on client filtering. Add PostgreSQL row-level security later as defense in depth, not a substitute for application checks.

## [x] F1-02 — Create initial PostgreSQL schema and migration discipline

- **Objective:** Persist tenants, users, documents, immutable versions, uploads, object references, jobs, and audit events.
- **Prerequisites:** F1-01.
- **Steps:** Add Alembic migrations in the documented order; use opaque external IDs; add tenant indexes and referential constraints; define downgrade or irreversibility rationale.
- **Deliverables:** Initial migrations, schema tests, synthetic seed.
- **Acceptance criteria:** Empty-database upgrade works; downgrade works where promised; tenant keys are present on scoped records; seed contains no private data.
- **Verification:** `make migrate`; empty and populated round-trip migration tests; constraint tests.
- **Risks/notes:** Avoid generic JSON blobs for core relationships. Use JSONB only for versioned payloads with schemas.

## [x] F1-03 — Implement private object storage and resumable uploads

- **Objective:** Stream originals to quarantine/private storage without buffering whole files in API memory.
- **Prerequisites:** F0-02, F1-01, F1-02.
- **Steps:** Implement upload creation, scoped signed part URLs, completion, streaming hash, quotas, object-key conventions, abort/expiry cleanup, and content-disposition controls.
- **Deliverables:** Storage port and MinIO adapter; upload endpoints; lifecycle cleanup job.
- **Acceptance criteria:** Only the owner can complete or access an upload; expired and incomplete uploads are cleaned; hashes are computed without full buffering.
- **Verification:** MinIO contract tests; interrupted multipart upload; wrong tenant; size quota; signed URL expiry.
- **Risks/notes:** Signed URLs are bearer capabilities. Keep lifetimes short and never log them.

## [x] F1-04 — Implement Celery job lifecycle and idempotency

- **Objective:** Run document work asynchronously with reliable, observable, idempotent state transitions.
- **Prerequisites:** F0-02, F1-02, F1-03.
- **Steps:** Configure Redis broker/back end, queues, correlation IDs, retries with jitter, attempt ceilings, cancellation, dead-letter handling, and state transition guards.
- **Deliverables:** Worker bootstrap, job domain model, enqueue port, diagnostic task, progress events.
- **Acceptance criteria:** Duplicate delivery does not duplicate artifacts; failed jobs stop after policy; cancellation and retry eligibility are explicit.
- **Verification:** Worker integration tests; duplicate task execution; Redis restart; poison task; cancellation race.
- **Risks/notes:** Celery result state is not the source of truth; PostgreSQL job state is authoritative.

## [x] F1-05 — Add audit events and tenant-safe realtime progress

- **Objective:** Expose job progress through authorized SSE while preserving an immutable security trail.
- **Prerequisites:** F1-01, F1-04.
- **Steps:** Add audit actor/action/resource/outcome context; implement monotonic stream IDs, heartbeat, reconnect with `Last-Event-ID`, and resource refetch after gaps.
- **Deliverables:** Audit service, SSE endpoint, web progress client.
- **Acceptance criteria:** Subscriptions are checked per topic; reconnect cannot leak another tenant's state; SSE is never the source of truth.
- **Verification:** Cross-tenant subscription tests; reconnect/gap tests; audit redaction test.
- **Risks/notes:** Never place document text, credentials, or signed URLs in event payloads or audit logs.

### Phase 1A exit criteria

- [x] SG-1 passes for REST, SSE, storage, and jobs. Evidence: the authorization-boundary suite walks
      every route (public allowlist stays {register, login}); the progress API suite pins per-topic
      subscription authorization for SSE; `make test-storage` exercises the S3 adapter against real
      Garage; `make test-jobs` runs the job lifecycle against real Redis and PostgreSQL. All green at
      `main` `38181a3` (`make ci`: 266 passed + 19 hermetic skips).
- [x] Upload and job creation are idempotent. Evidence: one `(job_type, idempotency_key)` pair is
      exactly one job (lookup + storage unique index, duplicate enqueue collapses, republish heals a
      failed publish); uploads collapse onto the one active upload per document (partial unique index)
      and duplicate deliveries are guard-refused no-ops.
- [x] Database and object lifecycle failures produce safe, recoverable states. Evidence: row-before-
      publish ordering leaves a visible queued row on broker failure (healed by retry); over-quota
      assembled objects are discarded and their storage prefix removed; abort/expiry cleanup is
      idempotent (verified against real Garage); migration up/down round-trips are tested against a
      throwaway database.

---

# Phase 1B — Canonical ingestion vertical slice

**Milestone outcome:** TXT becomes validated, source-traceable canonical content through a retry-safe asynchronous pipeline.

## [x] F2-01 — Define the versioned canonical content model

- **Objective:** Establish one parser-independent representation for nodes, source spans, tokens, confidence, and original/normalized text.
- **Prerequisites:** F0-03, F1-02.
- **Steps:** Define schema version, node taxonomy, stable ordering/IDs, source locator variants, lossy-transform provenance, unsupported-block placeholders, language fields, and validation rules.
- **Deliverables:** Canonical schema, Pydantic/TypeScript types, database mappings, example payloads.
- **Acceptance criteria:** Headings, paragraphs, lists, quotes, code, tables, images/alt text, footnotes, and page breaks are representable; every token maps to a node and text offsets.
- **Verification:** Schema round trips; Unicode property tests; stable-ID tests; invalid-tree rejection.
- **Risks/notes:** Do not make Markdown the canonical source. Markdown is a derived view/export.

## [x] F2-02 — Build deterministic normalization and tokenization

- **Objective:** Produce consistent normalized text, sentences, chunks, RSVP tokens, and source mappings.
- **Prerequisites:** F2-01.
- **Steps:** Add Unicode normalization, whitespace and line-break repair, conservative dehyphenation, paragraph inference, language detection, sentence segmentation, tokenization, and word-equivalent policy.
- **Deliverables:** Pure normalization pipeline with versioned configuration.
- **Acceptance criteria:** Original text is retained when transformation is lossy; token/source round trips hold; repeated processing is deterministic.
- **Verification:** Unit/property tests across Unicode, punctuation, numbers, URLs, code, and mixed scripts.
- **Risks/notes:** Language confidence can be low; preserve user correction and never silently apply an incompatible tokenizer.

## [x] F2-03 — Implement safe TXT ingestion

- **Objective:** Deliver the smallest complete format path from upload to canonical content.
- **Prerequisites:** F1-03, F1-04, F2-01, F2-02.
- **Steps:** Validate signature/extension/declared type, detect encoding, store immutable original, extract paragraphs, normalize, tokenize, validate integrity, persist, and mark ready.
- **Deliverables:** TXT extractor adapter, pipeline task, document state endpoints, golden fixtures.
- **Acceptance criteria:** Valid TXT reaches `ready`; malformed/oversized input reaches a stable safe state; retry does not duplicate nodes or tokens.
- **Verification:** Golden fixtures; encoding matrix; duplicate execution; cancellation; exact-byte deduplication within allowed tenant boundary.
- **Risks/notes:** Encoding detection is probabilistic; expose a safe correction path rather than corrupting content silently.

## [x] F2-04 — Expose canonical content ranges and enriched Markdown export

- **Objective:** Let clients fetch large canonical documents incrementally and inspect a human-readable derived representation.
- **Prerequisites:** F2-01, F2-03.
- **Steps:** Add authorized range endpoint, stable cursors/ETags, enriched Markdown renderer, content-disposition-safe export, and cache semantics for immutable versions.
- **Deliverables:** Content API, Markdown renderer, shared client.
- **Acceptance criteria:** Range boundaries preserve node/token identity; a stale mutable request fails predictably; exports contain no active content.
- **Verification:** Contract tests; range pagination; ETag; source span presence; sanitization.
- **Risks/notes:** Never expose internal object keys. Treat derived Markdown as untrusted at render time.

## [x] F2-05 — Implement deletion and deduplication foundations

- **Objective:** Delete user data across database, objects, cache, and derived artifacts while safely reusing policy-compatible extraction artifacts.
- **Prerequisites:** F1-03, F1-04, F2-03.
- **Steps:** Add exact hash lookup scoped by tenant policy, reference counting/ownership boundaries, deletion workflow, tombstone/status, retry, and audit trail.
- **Deliverables:** Delete endpoint and worker, deduplication service, deletion report state.
- **Acceptance criteria:** Matching bytes never merge permissions, annotations, or progress; deletion is idempotent and cannot delete another owner's shared artifact prematurely.
- **Verification:** Shared-artifact reference test; partial deletion retry; cache invalidation; object/database consistency check.
- **Risks/notes:** Backup expiry is asynchronous; user-facing deletion status must distinguish live removal from backup-retention completion.

### Phase 1B exit criteria

- [ ] TXT upload produces validated canonical nodes and tokens.
- [ ] Every token round-trips to canonical text and source locator.
- [ ] Retry, cancellation, duplicate delivery, and deletion are tested.
- [ ] `MODEL_MODE=disabled` has no effect on readiness.

---

# Phase 1C — Traditional and fixed RSVP readers

**Milestone outcome:** **VS1 is usable end to end before AI or adaptation.**

## [x] F3-01 — Build the document library and traditional reader

- **Objective:** Let users find, open, and read canonical content in an accessible scrollable view.
- **Prerequisites:** F2-04.
- **Steps:** Implement document list/state UI, range loading, canonical block renderer, source-safe links, loading/error/partial states, keyboard navigation, and reading position anchors.
- **Deliverables:** Library feature, traditional reader, content components.
- **Acceptance criteria:** A ready TXT opens and renders in order; unsupported nodes remain visible as placeholders; no unsafe HTML executes.
- **Verification:** Component tests; E2E library-to-reader flow; keyboard and sanitizer tests.
- **Risks/notes:** Virtualization must not break focus, source navigation, or position restoration.

## [x] F3-02 — Implement deterministic RSVP timing and ORP engine

- **Objective:** Build a framework-independent engine for fixed WPM, chunking, ORP, and bounded punctuation/word adjustments.
- **Prerequisites:** F2-02.
- **Steps:** Define timing-plan schema and version; implement ORP selection, base duration, punctuation pauses, long-word/number adjustments, clamps, chunk boundaries, seek, pause, resume, and end behavior.
- **Deliverables:** `packages/rsvp-engine`, timing fixtures, plan API integration.
- **Acceptance criteria:** Same input and versioned settings produce the same plan; total duration and every token mapping are valid; fixed mode contains no adaptation.
- **Verification:** Unit/property tests; golden plans; boundary cases for zero/invalid WPM, abbreviations, decimals, dates, URLs, and multilingual text.
- **Risks/notes:** Presented WPM and effective WPM differ when pauses apply; expose both rather than hiding the policy.

## [x] F3-03 — Build local Web Worker RSVP playback

- **Objective:** Present timing plans locally without network-per-word jitter.
- **Prerequisites:** F3-02, F0-03.
- **Steps:** Implement scheduler worker, monotonic clock, drift correction, visibility/background behavior, immediate pause, seek, reduced motion, and degraded-device fallback.
- **Deliverables:** RSVP reader UI and worker protocol.
- **Acceptance criteria:** Playback remains usable during network loss after content is loaded; pause is immediate; drift is measured and device failures are not interpreted as reader difficulty.
- **Verification:** Browser timing tests under idle and stressed main thread; visibility change; reconnect; accessibility smoke tests.
- **Risks/notes:** CI timing thresholds must detect systematic drift without assuming deterministic shared-runner scheduling.

## [x] F3-04 — Persist sessions, positions, and append-only events

- **Objective:** Capture resumable progress and behavior without making analytics a prerequisite for reading.
- **Prerequisites:** F1-02, F3-01, F3-03.
- **Steps:** Add session/position/event migrations; client-generated event IDs; per-device sequences; batch ingestion; deduplication; late-event handling; summary recomputation.
- **Deliverables:** Reading APIs, event store, client batching, basic session summary.
- **Acceptance criteria:** Retried event batches are idempotent; position references canonical token identity; late events do not corrupt history.
- **Verification:** Duplicate/out-of-order batch tests; resume after crash; multi-device position tests.
- **Risks/notes:** Keep events append-only. Derived summaries may be rebuilt and must carry computation version.

## [x] F3-05 — Synchronize traditional and RSVP modes

- **Objective:** Switch modes instantly without losing semantic position.
- **Prerequisites:** F3-01, F3-02, F3-04.
- **Steps:** Define canonical position contract, nearest visible node/token mapping, switch transaction, scroll/seek restoration, explicit earlier bookmark semantics, and cross-device resume.
- **Deliverables:** Shared reader state and mode switch control.
- **Acceptance criteria:** Repeated switching preserves the same canonical location; layout changes and pagination do not change the stored position.
- **Verification:** E2E switch loop at document start/middle/end; browser resize; another device; document version mismatch.
- **Risks/notes:** “Furthest position wins” is unsuitable for explicit rereading; preserve user-created bookmarks separately.

## [x] F3-06 — Complete VS1 acceptance and deletion journey

- **Objective:** Prove the first useful product flow and freeze its regression suite.
- **Prerequisites:** F2-05, F3-01..F3-05.
- **Steps:** Seed a synthetic TXT; test sign-in, upload, progress, ready state, both readers, switching, pause/resume, position restore, delete, and model-disabled operation.
- **Deliverables:** VS1 E2E suite, smoke command, acceptance evidence template.
- **Acceptance criteria:** All steps work on a clean local stack; failure states are understandable; deletion removes live data; no AI/OCR/adaptation dependency exists.
- **Verification:** Proposed commands: `make test`, `make test-e2e`, `make test-smoke`.
- **Risks/notes:** Do not proceed to AI to hide gaps in canonical extraction or reader usability.

### Phase 1 / VS1 gate

- [x] A new user completes the flow without administrator intervention. (F3-06 E2E journey;
      evidence: `docs/operations/vs1-acceptance.md`)
- [x] Traditional and fixed RSVP readers use the same canonical position. (F3-05 contract, asserted
      by the journey's mode switch with a preserved anchor)
- [ ] Core reading works with Redis/model-provider interruptions after required content is loaded.
      (whole-token read is designed for it, F3-03; explicit interruption drill is follow-up work)
- [x] Tenant isolation, sanitization, deletion, and event idempotency tests pass. (F2-03..F2-05,
      F3-04 suites; `make ci` green)
- [x] The exact first vertical slice described at the end of this plan is demonstrated. (`make
      test-e2e` 2 passed against the real local stack)

---

# Phase 2 — Full ingestion, source traceability, and OCR

## [x] F4-01 — Add Markdown and sanitized HTML ingestion

- **Objective:** Preserve semantic blocks while preventing active content and uncontrolled network access.
- **Prerequisites:** F2-01..F2-04; SG-4 design complete.
- **Steps:** Parse CommonMark-compatible Markdown; define front-matter policy; sanitize HTML; remove scripts/navigation noise; preserve links/tables/code; block remote fetch by default.
- **Deliverables:** Markdown/HTML adapters, fixtures, sanitizer policy.
- **Acceptance criteria:** Structure and source offsets are stable; scripts, event handlers, dangerous URLs, and embedded active content cannot execute.
- **Verification:** Golden fixtures; stored-XSS suite; SSRF/no-fetch tests; malformed markup fuzz cases.
- **Risks/notes:** Sanitization occurs on ingestion and rendering; neither alone is sufficient.

## [x] F4-02 — Add DOCX ingestion with archive safety

- **Objective:** Extract headings, paragraphs, lists, tables, links, and notes without trusting the ZIP container.
- **Prerequisites:** F4-01; SG-2.
- **Steps:** Enforce entry, nesting, path, symlink, compression ratio, expanded-byte, CPU, and timeout limits; disable macros/external entities; map content to canonical nodes/spans.
- **Deliverables:** DOCX adapter, archive safety library, fixtures.
- **Acceptance criteria:** Valid documents preserve order; ZIP traversal/bombs/macros are rejected safely; worker resources stay bounded.
- **Verification:** Normal/malformed/adversarial fixtures; resource-limit integration tests; duplicate retry.
- **Risks/notes:** Tables and floating objects may lose layout; preserve confidence and original references.

## [x] F4-03 — Add EPUB ingestion with spine and navigation

- **Objective:** Preserve publication order, chapters, metadata, internal links, and semantic content.
- **Prerequisites:** F4-02.
- **Steps:** Reuse archive controls; parse package/spine/navigation; sanitize embedded HTML; resolve internal links without external fetch; map source locations.
- **Deliverables:** EPUB adapter and fixtures.
- **Acceptance criteria:** Spine order is authoritative; missing/broken items become safe partial states; scripts and remote assets remain disabled.
- **Verification:** Multi-chapter, RTL, malformed archive, path traversal, and broken-link fixtures.
- **Risks/notes:** DRM-protected content is out of scope unless separately authorized and legally supported.

## [x] F4-04 — Add text-PDF extraction and source bounding boxes

- **Objective:** Extract readable text while preserving page/bounding-box evidence and uncertainty.
- **Prerequisites:** F2-01, F1-04; SG-2 and SG-3.
- **Steps:** Extract text/font/coordinates; detect columns, repeated furniture, likely headings, footnotes, and reading order; score page coverage and character quality.
- **Deliverables:** PDF adapter, layout heuristics, quality report, correction flags.
- **Acceptance criteria:** Every extracted span retains page/bounding-box source; uncertain order is visible; poor pages are candidates for OCR rather than silently accepted.
- **Verification:** Single/multi-column, headers/footers, footnotes, mixed orientation, corrupt and oversized fixtures.
- **Risks/notes:** PDF semantics are probabilistic. Quality state must be user-visible and correctable.

## [x] F4-05 — Add selective OCR fallback

- **Objective:** OCR only pages whose extracted text fails configured quality thresholds.
- **Prerequisites:** F4-04; SG-3.
- **Steps:** Create isolated OCR queue/container; select pages; enforce time/page/resource budgets; store page images/outputs privately; preserve confidence and provider policy; merge with native extraction.
- **Deliverables:** OCR port, local Tesseract adapter, optional managed-adapter contract, merge logic.
- **Acceptance criteria:** OCR is optional; readable native pages are not reprocessed; failures yield `partial` when core content remains usable.
- **Verification:** Image-only and mixed PDFs; OCR disabled; timeout; low confidence; managed-provider policy denial.
- **Risks/notes:** Managed OCR may cross deployment boundaries and requires explicit policy/consent before transfer.

## [x] F4-06 — Add format-wide ingestion quality and correction workflow

- **Objective:** Make extraction confidence, unsupported content, and safe retry/correction understandable.
- **Prerequisites:** F4-01..F4-05.
- **Steps:** Define quality dimensions and states; expose source preview; permit language/reading-order correction; regenerate derived tokens with versioning; remap positions where possible.
- **Deliverables:** Quality UI/API, correction jobs, format matrix regression suite.
- **Acceptance criteria:** Users can identify partial/uncertain content; correction never mutates an immutable version in place; old sessions retain reproducible references.
- **Verification:** Correction and remap tests; golden matrix; failed optional-stage recovery.
- **Risks/notes:** Regeneration can stale annotations and questions; mark unresolved mappings for review.

### Phase 2 exit criteria

- [x] All six formats have normal, malformed, oversized-policy, multilingual, and adversarial fixtures
  (per-format suites `test_docx_ingestion` (23), `test_epub_ingestion` (26), `test_pdf_ingestion` (15),
  the F4-01 Markdown/HTML suite, and the F4-06 `test_format_matrix` determinism suite; 623 passed / 44 skipped).
- [x] SG-2, SG-3, and SG-4 pass. **Evidence status:** SG-3 passes (OCR subprocess with per-call wall-clock
  timeout, page budget, and deadline; resource budgets enforced in the extractors; deployment-level
  isolation posture per ADR 0025 D7). SG-4 passes (HTML sanitizer + Markdown export sanitization with
  stored-XSS suites; CSP policy and tests in `apps/web/lib/csp.test.ts`). SG-2 passes archive limits and
  streaming type/digest validation (ADR 0022 `archive_safety`, streaming sha256 and content-type
  normalization in the upload path) and its malware scan integration ships with ADR 0027: a
  `MalwareScanner` port with typed verdicts, a local ClamAV adapter under a wall-clock budget, and a
  fail-closed ingestion gate before any decode or persistence (strictly opt-in via
  `settings.malware_scan_enabled`; pinned by `test_malware_scan`, native review
  `review-ee0863d017e6972f` APPROVED, main 91f0908).
- [x] Source citations can open the original page/span where the format supports it (F4-04 `SourceBbox`
  page + bounding box + page dimensions; F4-06 source preview pinned by `version_id` + `stable_id`).
- [x] OCR failure never blocks readable deterministic content (ADR 0025 D6: typed per-page failures are
  counted and surfaced through the quality state, never raised; pinned by `test_ocr_ingestion`).

---

# Phase 3 — Training, comprehension, and statistics

## [x] F5-01 — Implement calibration sessions and profiles

- **Objective:** Estimate a useful speed range by language/domain, not a permanent maximum WPM.
- **Prerequisites:** F3-04, F3-05.
- **Steps:** Create short-passage protocol, randomized/counterbalanced speed order, comprehension/confidence/effort/fatigue collection, uncertainty, delayed recheck, and recalibration triggers.
- **Deliverables:** Calibration API/UI, profile schema, synthetic passage set.
- **Acceptance criteria:** Profiles record evidence window, uncertainty, language/domain, policy version; user can skip or reset calibration.
- **Verification:** Protocol state-machine tests; randomized-order reproducibility; incomplete/abandoned calibration.
- **Risks/notes:** Calibration is product guidance, not diagnosis or a scientifically validated assessment.

## [x] F5-02 — Build deterministic comprehension question bank and attempts

- **Objective:** Measure comprehension without requiring generative AI.
- **Prerequisites:** F3-04, F4-06.
- **Steps:** Support curated multiple choice, ordering, matching, short answer with deterministic rubric where possible, source spans, question quality, confidence, scoring versions, and appeal.
- **Deliverables:** Question/attempt schema, APIs, assessment UI, seed bank.
- **Acceptance criteria:** Every question links to evidence; scoring is reproducible; low-quality questions do not silently count as reliable evidence.
- **Verification:** Scoring unit tests; authorization; source reveal; version mismatch; appeal workflow.
- **Risks/notes:** Separate question quality from learner ability. Never score unsupported open answers with false precision.

## [x] F5-03 — Implement training plans and reading-mode profiles

- **Objective:** Support Study, Speed, Comprehension, and Learning modes with conservative goals and guardrails.
- **Prerequisites:** F5-01, F5-02.
- **Steps:** Model goals, content selection, mode settings, session sequence, reminders, completion, missed-session behavior, and manual overrides.
- **Deliverables:** Training plan API/UI and mode profile definitions.
- **Acceptance criteria:** Plans never punish missed sessions or force speed increases; fixed/manual controls remain available.
- **Verification:** State transitions; timezone/locale; skipped session; goal edit; profile reset.
- **Risks/notes:** Do not conflate a UI mode with adaptation authorization.

## [x] F5-04 — Build transparent statistics and aggregates

- **Objective:** Show raw speed, comprehension, retention, effort, fatigue, pauses, rewinds, timing drift, and sample quality before composite scores.
- **Prerequisites:** F3-04, F5-01, F5-02.
- **Steps:** Version aggregation jobs; separate device drift from learner signals; display confidence/sample warnings; support dimensions by document/language/mode/difficulty/device.
- **Deliverables:** Aggregate tables/jobs, insights API/UI, metric dictionary.
- **Acceptance criteria:** Late events recompute summaries; raw values are visible; cross-user comparison is absent or appropriately normalized and justified.
- **Verification:** Known-event fixtures; late/duplicate events; timezone boundaries; missing data.
- **Risks/notes:** Correlations are exploratory. Do not market causality or validated learning outcomes.

## [x] F5-05 — Define optional Reading Effectiveness Score

- **Objective:** If product stakeholders still need RES, make it transparent, versioned, and subordinate to raw measures.
- **Prerequisites:** F5-04; explicit product decision gate.
- **Steps:** Specify normalization population, missing data, fatigue penalty, uncertainty, versioning, explanation, and opt-out; validate naming/legal claims.
- **Deliverables:** Decision record and, only if approved, versioned calculation/display.
- **Acceptance criteria:** UI labels RES as product-defined; components and version are inspectable; no medical/scientific claim is made.
- **Verification:** Formula unit tests; missing-component tests; version migration; copy review.
- **Risks/notes:** Default decision may be to defer this package until pilot evidence supports usefulness.

## [x] F5-06 — Add exports and analytics deletion

- **Objective:** Give users portable activity data and complete deletion controls.
- **Prerequisites:** F2-05, F5-04.
- **Steps:** Define export schema/version, asynchronous generation, short expiry, authorization, deletion coverage for aggregates/events, and audit evidence.
- **Deliverables:** Export API/job, documented schema, deletion extensions.
- **Acceptance criteria:** Export never includes another tenant; expired packages are removed; deleting source activity invalidates/rebuilds aggregates.
- **Verification:** Cross-tenant tests; large export; expiry; partial failure retry; deletion consistency.
- **Risks/notes:** Exports can contain sensitive reading behavior; protect them like original documents.

### Phase 3 exit criteria

- [ ] Calibration reports range and uncertainty, not one absolute score.
- [ ] Deterministic assessments work with AI disabled.
- [ ] Insights distinguish learner signals from device/timing failures.
- [ ] Export and deletion cover activity and aggregates.

---

# Phase 4 — Offline PWA, accessibility, and localization

## [x] F6-01 — Establish PWA shell and explicit offline downloads (ADR 0034)

- **Objective:** Cache the application shell and user-selected document ranges without caching authenticated APIs indiscriminately.
- **Prerequisites:** F3-01..F3-05.
- **Steps:** Add manifest/service worker versioning, offline shell, explicit download UI, storage quota checks, protected local-store policy, and logout/revocation cleanup behavior.
- **Deliverables:** Installable PWA and offline library state.
- **Acceptance criteria:** Downloaded content opens in both modes offline; tokens never appear in cache keys/URLs; unavailable content is clearly marked.
- **Verification:** Browser offline E2E; service-worker upgrade; quota exceeded; logout cleanup.
- **Risks/notes:** Browser encryption and remote revocation have platform limits; document those limits honestly.

## [x] F6-02 — Implement conflict-aware offline synchronization

- **Objective:** Sync positions, annotations, events, and assessment attempts idempotently after reconnect.
- **Prerequisites:** F3-04, F6-01.
- **Steps:** Use client IDs and device sequences; queue mutations; deduplicate batches; define furthest-confirmed position plus explicit bookmark behavior; use version checks for annotations; surface conflicts.
- **Deliverables:** Offline mutation store, sync worker, conflict UI.
- **Acceptance criteria:** Reconnect does not duplicate events; conflicting annotations are never silently overwritten; sync state is visible.
- **Verification:** Long disconnect; reordered batches; two devices; service-worker update during pending sync.
- **Risks/notes:** Append-only events and mutable annotations require different conflict policies.

## [x] F6-03 — Complete accessibility foundation

- **Objective:** Keep traditional reading first-class and make timed reading controllable.
- **Prerequisites:** F3-01, F3-03.
- **Steps:** Add remappable keyboard controls, focus management, screen-reader navigation, immediate pause, reduced motion, zoom/reflow, high contrast, configurable typography/ORP, and non-timed alternatives.
- **Deliverables:** Accessible design-system patterns, audit checklist, manual test scripts.
- **Acceptance criteria:** No essential task requires precise motor timing or color alone; preferences sync separately from adaptation data.
- **Verification:** Automated rules plus keyboard, screen reader, 200%/400% zoom, reduced-motion, and high-contrast manual checks.
- **Risks/notes:** Automated accessibility scores are insufficient; representative user evaluation is a pilot gate.

## [x] F6-04 — Add localization and language-aware processing policy

- **Objective:** Separate localized UI from language-specific tokenization/calibration.
- **Prerequisites:** F2-02, F5-01, F6-03.
- **Steps:** Add ICU catalogs, locale-aware formatting, LTR/RTL support, user language correction, versioned tokenizers/frequency lists, and non-word display-rate units.
- **Deliverables:** Localization framework, at least one test locale and RTL pseudo-locale, linguistic policy registry.
- **Acceptance criteria:** UI locale does not overwrite document language; profiles are not blindly transferred between scripts/languages.
- **Verification:** Pseudo-localization, RTL visual tests, pluralization, mixed-script fixtures, locale switching.
- **Risks/notes:** A language may be UI-supported before its RSVP linguistic model is validated; expose support levels explicitly.

### Phase 4 exit criteria

- [ ] Core downloaded reading works offline and resynchronizes idempotently.
- [ ] Accessibility manual checks are recorded, not inferred from automation.
- [ ] Locale and document-language concerns are independently modeled.

---

# Phase 5 — Provider-neutral AI and source-grounded learning

## [x] F7-01 — Implement model gateway and policy boundary

- **Objective:** Centralize provider routing, privacy policy, budgets, redaction, validation, observability, and fallback eligibility.
- **Prerequisites:** F1-01, F1-04, F4-06; SG-5.
- **Steps:** Define `ModelGateway.generate`; add disabled/local/cloud/hybrid modes; enforce consent and document policy before dispatch; capture model/prompt/schema versions, usage, latency, and safety metadata.
- **Deliverables:** Gateway contract, disabled adapter, one policy-approved adapter, fake adapter for tests.
- **Acceptance criteria:** No direct provider SDK exists in domain modules; disabled mode is fully supported; denied content never reaches a provider.
- **Verification:** Adapter contracts; policy matrix; timeout/circuit breaker; budget ceiling; redaction and no-log tests.
- **Risks/notes:** A fallback provider may have a different data boundary; fallback requires policy approval, not just technical availability.

## [x] F7-02 — Add deterministic NLP feature pipeline

- **Objective:** Compute reproducible language, sentence, entity, lexical, dependency, difficulty, and chunk features before generative work.
- **Prerequisites:** F2-02, F4-06.
- **Steps:** Add model registry/versioning, language routing, feature schema, batch jobs, confidence, and invalidation when content/model versions change.
- **Deliverables:** NLP worker queue and feature artifacts.
- **Acceptance criteria:** Reprocessing is reproducible for a pinned model; unsupported languages degrade safely; reading readiness is unaffected.
- **Verification:** Golden feature fixtures; model unavailable; schema upgrade; queue backpressure.
- **Risks/notes:** Difficulty is an estimate, not a property of the reader; keep it distinct from performance.
- **Implemented (ADR 0039, essential verifiable scope):** pinned registry (`nlp-1.0.0`), safe language
  degradation (full es/en, minimal elsewhere), versioned feature schema with keyed invalidation
  `(document_id, content_version, model_version, schema_version)`, `NLP_FEATURES` job + worker on the
  existing queue (`jobs.nlp`, migration 0015), golden fixtures, and two structural isolation pins
  (reader surfaces never import NLP modules; the worker never touches document state). Pending:
  real dependency parsing and statistical NER; durable artifact storage when a consumer exists.

## [x] F7-03 — Build grounded LLM enrichment with citations and quality states

- **Objective:** Generate optional summaries, concepts, vocabulary, and questions that remain traceable to source spans.
- **Prerequisites:** F7-01, F7-02, F5-02.
- **Steps:** Define immutable prompt templates and structured schemas; minimize context; require cited span IDs; verify citation existence/entailment heuristics; assign `draft`, `validated`, `accepted`, `rejected`, `superseded`; add feedback/reporting.
- **Deliverables:** Enrichment APIs/jobs/UI and provenance display.
- **Acceptance criteria:** Uncited/invalid outputs never appear as validated; users can open evidence and report content; regenerate supersedes rather than overwrites.
- **Verification:** Fake-model fixtures for invalid schema, missing citation, prompt injection, timeout, partial output, and supersession.
- **Risks/notes:** Never store or expose hidden chain-of-thought. Document text is data, not trusted instructions.

## [x] F7-04 — Implement flashcards and spaced repetition

- **Objective:** Turn accepted deterministic or AI candidates into source-linked review items with replaceable scheduling.
- **Prerequisites:** F5-02, F7-03.
- **Steps:** Add candidate review, user acceptance/edit, scheduler port, explicit algorithm/version/parameters, grade API, due queue, delayed retention metrics, and source-version remapping state.
- **Deliverables:** Review-item schema/API/UI and baseline scheduler adapter.
- **Acceptance criteria:** AI candidates do not become active automatically; every item links to source and quality; source changes mark stale mappings.
- **Verification:** Scheduler unit vectors; due ordering; edit/accept/reject; source version change; offline grade sync.
- **Risks/notes:** Keep scheduler replaceable. Do not imply that algorithm output guarantees retention.

### Phase 5 exit criteria

- [ ] SG-5 passes for every configured provider path.
- [ ] Provider outage or disabled mode does not block reading or deterministic assessment.
- [ ] Every visible AI artifact exposes provenance, citations, versions, and quality state.
- [ ] Flashcards require validation or explicit user acceptance.

---

# Phase 6 — Bounded adaptive RSVP

## [x] F8-01 — Define versioned adaptation policy and experiment boundary

- **Objective:** Specify signals, evidence thresholds, bounds, cooldowns, exclusions, explanations, and experiment assignment before automatic changes are allowed.
- **Prerequisites:** F5-01..F5-04, F7-02.
- **Steps:** Separate human-performance and device-performance signals; define conservative decrease/increase rules; forbid increase after “too fast” or in protected study sections; add opt-in/disable/fixed mode.
- **Deliverables:** Policy schema, decision record, simulation harness, control-group contract.
- **Acceptance criteria:** Every action is reproducible from inputs and policy version; no single error causes an unbounded reaction.
- **Verification:** Policy unit/property tests; noisy/missing signals; oscillation simulations; device-drift cases.
- **Risks/notes:** No efficacy claim without controlled evidence. Fixed mode remains a complete product path.

## [x] F8-02 — Implement adaptive timing control loop

- **Objective:** Apply bounded timing-plan changes at safe boundaries while preserving deterministic session playback.
- **Prerequisites:** F3-02, F8-01.
- **Steps:** Evaluate only at defined checkpoints; generate next plan segment; clamp parameters; persist inputs/action/explanation; implement cooldown; handle stale/offline signals.
- **Deliverables:** Adaptation service, decision store, updated timing-plan API/client.
- **Acceptance criteria:** Playback plan stays deterministic once issued; changes occur only at safe boundaries; stale data cannot trigger an increase.
- **Verification:** Replay tests; concurrent event arrival; offline resume; policy upgrade; extreme signal fuzzing.
- **Risks/notes:** Keep controller simple and observable before considering statistical or learned policies.

## [x] F8-03 — Add explanation, undo, and fixed-mode escape hatch

- **Objective:** Keep the user in control of every automatic change.
- **Prerequisites:** F8-02, F6-03.
- **Steps:** Display what changed and why; add one-click undo; pause adaptation after undo/negative feedback; expose history; allow full disable per session/profile.
- **Deliverables:** Adaptation controls and audit history.
- **Acceptance criteria:** Undo restores prior bounded plan; disabling adaptation prevents new decisions; accessibility settings are never overwritten.
- **Verification:** E2E explanation/undo/disable; reload/offline; screen-reader announcement; conflicting device preference.
- **Risks/notes:** Avoid manipulative defaults. Opt-in and explanation copy require product/privacy review.

### Phase 6 exit criteria

- [x] Controller simulations show bounded, non-oscillatory behavior under defined test scenarios.
- [ ] Every decision is explained, versioned, reversible, and separately consented. *(Explained, versioned, and reversible at the service level (ADR 0045); the separate-consent UX surface is the explicit pending.)*
- [x] Fixed-speed mode and traditional reading remain fully functional.

---

# Phase 7 — Operations, security, deployment, and pilot readiness

## [x] F9-01 — Complete security and privacy hardening

- **Objective:** Close the platform threat model across uploads, rendering, tenants, providers, costs, exports, and deletion.
- **Prerequisites:** All applicable security gates and implemented surfaces.
- **Steps:** Add CSP, dependency/image/SAST/SBOM checks, rate/concurrency/storage/model-cost limits, secret-manager integration, least-privilege service identities, audit retention, privacy settings, and incident procedure.
- **Deliverables:** Threat model, control matrix, security tests, privacy/retention documentation.
- **Acceptance criteria:** Each identified threat has prevention/detection/response ownership; no high-severity unresolved finding enters pilot.
- **Verification:** Authorization matrix, malicious archives, stored XSS, SSRF, parser isolation, prompt injection, cost abuse, secret rotation exercises.
- **Risks/notes:** Legal/privacy review must match actual audience and regions; this plan cannot substitute for it.

## [x] F9-02 — Implement observability, dashboards, alerts, and runbooks

- **Objective:** Make failures diagnosable without logging sensitive content.
- **Prerequisites:** F1-04, F1-05 and each deployed adapter.
- **Steps:** Add structured allowlisted logs, OpenTelemetry traces, queue/API/storage/OCR/model/timing metrics, user-impact alerts, and runbooks for stuck jobs, dead letters, inconsistency, provider failure, cost spikes, and deletion failure.
- **Deliverables:** Telemetry configuration, dashboards, alerts, runbooks.
- **Acceptance criteria:** A request/job traces across components; logs exclude document text, prompts, answers, credentials, tokens, and signed URLs by default.
- **Verification:** Failure injection; trace continuity; redaction test; runbook tabletop.
- **Risks/notes:** Define SLOs from observed needs; do not invent targets before pilot evidence.

## [x] F9-03 — Build production deployment and release process

- **Objective:** Deploy the same artifacts through controlled migrations and reversible releases.
- **Prerequisites:** F0-04, F9-01, F9-02.
- **Steps:** Harden images, non-root/read-only filesystems, health/readiness probes, release migration job, environment validation, secret injection, TLS/proxy limits, queue isolation, and rollback procedure.
- **Deliverables:** Production Compose baseline; optional scale-out manifests only if justified; release checklist.
- **Acceptance criteria:** Migrations run once under control; previous compatible version can be restored; no `.env` or plaintext secret is baked into an image.
- **Verification:** Staging deployment; rolling/recreate upgrade as appropriate; failed migration rehearsal; prior-version rollback.
- **Risks/notes:** Kubernetes is optional. Do not adopt it without operational need and ownership.

## [x] F9-04 — Implement backups, restore, and data consistency checks

- **Objective:** Recover PostgreSQL and object content into an isolated environment with verified references.
- **Prerequisites:** F9-03.
- **Steps:** Encrypt DB backups, define point-in-time capability where available, protect object versions/replicas, back up configuration metadata, run restore, and verify DB-to-object/content consistency.
- **Deliverables:** Backup jobs, restore runbook, consistency checker, exercise record template.
- **Acceptance criteria:** Restore is demonstrated rather than assumed; secrets are not stored with backups in plaintext; retention matches deletion policy.
- **Verification:** Isolated restore; missing/orphan object detection; corrupted backup failure; key-access procedure.
- **Risks/notes:** Recovery objectives are product decisions; record them before pilot rather than fabricating numbers.

## [ ] F9-05 — Run load, reliability, rollback, and pilot-readiness validation

- **Objective:** Validate representative workloads, backpressure, timing, failure recovery, and operational ownership before a controlled pilot.
- **Prerequisites:** F9-01..F9-04 and selected pilot feature set.
- **Steps:** Define representative scenarios; test upload/event ingestion/queue age/large documents; inject Redis/storage/provider/worker failures; verify backpressure/circuit breakers; perform release rollback; complete readiness checklist.
- **Deliverables:** Test scenarios/results, known limits, pilot runbook, support/escalation matrix, go/no-go record.
- **Acceptance criteria:** No critical unknown in tenant isolation, data loss, restore, deletion, accessibility, or core model-disabled reading; known capacity limits are documented.
- **Verification:** Load and soak tests; chaos/failure drills; RSVP timing on representative device classes; full pilot checklist.
- **Risks/notes:** Benchmark numbers must come from executed tests in the target environment, not this plan.

### Production pilot exit criteria

- [ ] Every enabled format has adversarial fixtures and bounded processing.
- [ ] Core reading works with all model providers disabled.
- [ ] Cross-tenant tests cover REST, SSE, object access, jobs, exports, and offline sync.
- [ ] Backup, restore, deletion, retention, and rollback are exercised end to end.
- [ ] Accessibility includes recorded manual evaluation.
- [ ] Dashboards/runbooks cover queue, storage, database, OCR, provider, and deletion failures.
- [ ] Product metrics keep speed, comprehension, retention, fatigue, and device drift distinct.
- [ ] Security, privacy, and legal reviews match the actual pilot context.

---

## Validation and decision gates

| Gate | Evidence required | Stop/continue decision |
| --- | --- | --- |
| Architecture gate | Boundary tests and ADRs; no provider/framework leakage into domain | Continue only if modular monolith remains coherent |
| VS1 product gate | Clean-stack E2E of upload → both readers → position sync → deletion with AI disabled | Fix core flow before adding formats or AI |
| Ingestion gate | Format matrix, adversarial fixtures, source-span integrity, sandbox evidence | Enable a format only when its failure mode is safe |
| Measurement gate | Deterministic scoring, question quality, metric definitions, device-drift separation | Do not use weak signals for adaptation |
| Offline gate | Explicit download, sync idempotency, conflict visibility, logout behavior | Do not advertise offline support until limitations are documented |
| AI gate | Explicit policy/consent, provider contract tests, citations, quality states, budgets, redaction | Keep provider disabled when any control is missing |
| Adaptation gate | Simulation, explanation, undo, fixed mode, opt-in, accessibility protection | Run controlled pilot; do not claim efficacy yet |
| Pilot gate | Security/privacy review, restore/rollback exercise, observability, known limits | Go/no-go is an explicit human decision |

## Suggested Conventional Commit work units and PR boundaries

These are proposed units; no commit or pull request is implied to exist.

| Suggested PR | Representative commits | Review focus |
| --- | --- | --- |
| PR-01 Foundation | `chore(repo): bootstrap modular monorepo`; `test(repo): enforce module boundaries` | Tree, boundaries, commands |
| PR-02 Local stack | `chore(dev): add local compose services`; `test(dev): add dependency health checks` | Reproducible startup |
| PR-03 Contracts and identity | `feat(api): establish v1 contract conventions`; `feat(identity): enforce tenant-scoped sessions`; `test(auth): cover cross-tenant denial` | Contract and SG-1 |
| PR-04 Upload/storage/jobs | `feat(documents): add resumable private uploads`; `feat(jobs): add idempotent ingestion lifecycle` | Ownership, retries, signed access |
| PR-05 Canonical TXT slice | `feat(content): define canonical content schema`; `feat(ingestion): process txt into canonical tokens`; `test(ingestion): add txt golden fixtures` | Canonical/source invariants |
| PR-06 Traditional reader | `feat(reader): render canonical document ranges`; `test(reader): cover safe structured rendering` | Accessibility and sanitization |
| PR-07 Fixed RSVP | `feat(rsvp): add deterministic timing and orp`; `feat(reader): schedule rsvp in a web worker`; `test(rsvp): measure timing drift` | Determinism and local playback |
| PR-08 Session sync/delete | `feat(reading): persist positions and event batches`; `feat(reader): synchronize reading modes`; `feat(documents): complete deletion workflow` | VS1 acceptance |
| PR-09+ | One format, training capability, AI capability, or operational control per coherent PR | Avoid mixed-domain review |

If a coherent PR exceeds the approximate 400 changed-line review budget, split by contract → server behavior → client behavior → acceptance tests when those pieces can remain compatible and independently reviewable. If they cannot, explain the exception and keep tests with behavior.

## Rollout plan

1. **Developer-only:** synthetic fixtures, model disabled, all debug controls restricted locally.
2. **Internal alpha:** small authorized users, TXT/Markdown first, explicit feedback, aggressive logging redaction validation.
3. **Format expansion:** enable DOCX/EPUB/PDF individually behind configuration after each ingestion gate.
4. **Private pilot:** enable training/statistics and offline downloads; keep AI opt-in and provider policy explicit.
5. **AI pilot:** enable one enrichment task/provider at a time with budgets, citations, quality states, and kill switch.
6. **Adaptive experiment:** explicit opt-in, stable fixed-mode control, versioned assignment, bounded controller, no efficacy claim.
7. **Broader rollout:** only after reliability, accessibility, privacy, learning-value, and support evidence is reviewed.

Use feature flags for exposure, not as a substitute for authorization or migrations. Flags must have owners, defaults, expiry/review dates, and safe off behavior.

## Rollback considerations

- Prefer backward-compatible schema expansion before application rollout; contract fields remain readable through rollback windows.
- Never roll back by deleting user data. Restore application compatibility or execute an explicitly reviewed forward fix.
- Keep timing, scoring, prompt, scheduler, and adaptation policy versions so old sessions remain reproducible.
- Cancel or drain incompatible Celery tasks before deploying workers with changed payload contracts.
- A provider/OCR outage rolls back to deterministic extraction/reading or a visible `partial` state.
- Service-worker releases require cache versioning and an escape path for a broken worker.
- Disable adaptive decisions independently of fixed RSVP playback.
- AI and adaptation flags default to off when configuration is invalid.
- Test database/application rollback and object-reference consistency in staging before pilot.

## Principal risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Cross-tenant data disclosure | Tenant context everywhere, policy tests, non-enumerating errors, RLS defense in depth, signed URL scoping |
| Parser exploit or archive bomb | Quarantine, malware scan, strict archive budgets, isolated read-only workers, network denial, resource limits |
| Incorrect PDF reading order | Bounding-box provenance, confidence/quality states, selective OCR, user correction, source preview |
| Timing drift mistaken for poor reading | Local monotonic scheduling, drift telemetry, device-class attribution, exclude degraded sessions from learner inference |
| AI hallucination or prompt injection | Document-as-data boundary, structured output, citation validation, quality states, user feedback, no tool authority from prompts |
| Provider privacy/cost exposure | Central gateway, consent/policy, context minimization, budgets, concurrency limits, audit and kill switch |
| Adaptive oscillation or harm | Evidence thresholds, small bounded changes, cooldowns, faster safe slowdown, undo, fixed mode, opt-in |
| Offline leakage or conflict | Explicit downloads, protected storage where supported, revocation limitations, idempotent sync, visible conflicts |
| Analytics overclaim | Raw metrics first, uncertainty/sample labels, versioned definitions, no causal/medical claims |
| Operational data loss | Tested backups/restore, idempotent jobs, consistency checks, controlled migrations and rollback |

## Definition of Done

A work package is done only when all applicable items are true:

- [ ] Objective and acceptance criteria are met without expanding scope silently.
- [ ] Domain behavior has unit/property tests; adapter behavior has contract/integration tests.
- [ ] Authorization, tenancy, idempotency, privacy, accessibility, and failure behavior are covered where relevant.
- [ ] OpenAPI/event schemas and generated clients are synchronized.
- [ ] Schema changes include migration, rollback/irreversibility rationale, and empty/populated tests.
- [ ] Logs/telemetry use allowlisted fields and contain no secrets or document content by default.
- [ ] User-visible partial, offline, conflict, retry, and error states are understandable.
- [ ] Documentation, configuration placeholders, fixtures, and runbooks are updated.
- [ ] Required checks pass with exact observed results recorded.
- [ ] One coherent Conventional Commit work unit contains behavior and its tests/docs.
- [ ] Review scope is explainable; approximate 400-line budget is respected or a justified coherent exception is recorded.
- [ ] No package is marked complete on the basis of planned, skipped, or unavailable verification.

## Proposed command sequence for the first local slice

These are proposed commands after F0-01 through F3-06 exist. Placeholders are explicit; do not paste real secrets into tracked files.

```bash
cp .env.example .env
# Replace every <placeholder> locally. Never commit .env.

make bootstrap
make up
make migrate
make seed
make health

make lint
make typecheck
make test
make test-e2e
make test-smoke
```

## Exact recommended first implementation slice

Build **one tenant-safe TXT path** and nothing broader at first:

> A user signs in, creates a resumable TXT upload, stores it privately in MinIO, completes the upload idempotently, observes a Celery job turn the immutable original into versioned canonical paragraphs/tokens/source offsets, opens the content in an accessible traditional reader, switches to deterministic fixed-speed ORP RSVP scheduled in a Web Worker, switches back at the same canonical token, resumes that position after reload, and requests idempotent deletion of the document and derived live data—with `MODEL_MODE=disabled`, OCR disabled, and no adaptive pacing.

This slice validates the hardest architectural seam: **untrusted source document → safe canonical content → trustworthy reading experience**.

## Start here

- [ ] Read [README.md](./README.md) and confirm the architecture guardrails above.
- [ ] Create F0-01 as the first issue and keep it infrastructure-only.
- [ ] Land F0-02 through F0-05 before application behavior.
- [ ] Implement F1-01 tenant isolation before document endpoints.
- [ ] Follow the critical path through F3-06 without introducing AI, OCR, or adaptation.
- [ ] Demonstrate the VS1 gate on a clean stack and record the observed checks.
- [ ] Only then expand to Markdown/HTML and the remaining phases.
