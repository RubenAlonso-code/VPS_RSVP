# Adaptive RSVP Learning Platform

An advanced, AI-assisted platform for learning, practicing, and measuring reading with **Rapid Serial Visual Presentation (RSVP)** and traditional page-based reading. The product goal is not to maximize words per minute at any cost. It is to help each learner find a sustainable personal range that balances **speed, comprehension, retention, and fatigue**.

> **Important:** This project is an educational and productivity tool, not a medical device. Reading recommendations, difficulty estimates, summaries, quizzes, and other AI-generated content are hypotheses that must be validated through user feedback and quality checks. They are not diagnoses or scientifically guaranteed outcomes.

## Quick Start

The development environment runs the web app, API, worker, PostgreSQL, Redis, object storage, and reverse proxy with Docker Compose.

### Prerequisites

- Git
- Docker Engine 25+ with Docker Compose v2
- 8 GB RAM minimum; 16 GB recommended for local OCR or local language models
- `make` (optional; every Make target has a Docker Compose equivalent)
- A cloud model API key **only** when a cloud LLM provider is enabled

### Start the platform

```bash
git clone <your-repository-url>
cd <repository-directory>

cp .env.example .env
# Edit .env. Keep generated secrets local and never commit them.

make bootstrap
make up
make migrate
make seed
```

Equivalent commands without `make`:

```bash
docker compose build
docker compose up -d
docker compose exec api alembic upgrade head
docker compose exec api python -m app.seed
```

Open the local URL configured by `APP_BASE_URL` (the example below uses `http://localhost:8080`). Create a local account, upload a TXT or Markdown file, wait for processing to finish, and start a calibration session.

### Verify the installation

```bash
make health
make test-smoke
```

Expected checks:

- The API health endpoint reports PostgreSQL, Redis, and object storage as available.
- The worker consumes a diagnostic task.
- A sample document moves from `queued` to `ready`.
- The PWA can start both RSVP and traditional reading sessions.
- Switching between reading modes preserves position.

## What the Platform Does

The platform turns heterogeneous documents into a structured reading model, enriches them with optional NLP/LLM features, presents them through an adaptive RSVP engine, and measures outcomes over time.

### Reading modes

| Mode | Primary goal | Typical behavior |
| --- | --- | --- |
| **Study** | Understand and annotate difficult material | Slower adaptive pacing, definitions, notes, highlights, and checkpoints |
| **Speed** | Explore a safe upper reading range | Controlled WPM increases with comprehension and fatigue guardrails |
| **Comprehension** | Optimize understanding under time pressure | Frequent checks, confidence ratings, targeted review, and rollback |
| **Learning** | Retain concepts over days or weeks | Flashcards, retrieval practice, spaced repetition, and source-linked review |

Every mode supports both:

- **RSVP view:** words or semantic chunks appear at a fixed visual anchor.
- **Traditional view:** structured content is displayed as a scrollable document.

Readers can switch instantly between views. Position is stored against canonical content tokens rather than pixels, so switching devices or layouts does not lose progress.

## Guiding Principles

1. **Comprehension before vanity metrics.** WPM is useful only alongside comprehension, retention, confidence, and fatigue.
2. **Deterministic core, optional AI.** Document reading and RSVP timing must continue when an LLM is unavailable.
3. **Source traceability.** Generated claims, questions, and summaries should link to the source spans that grounded them.
4. **User control.** Adaptation is bounded, explainable, reversible, and easy to disable.
5. **Privacy by design.** Users decide whether document content may leave the deployment boundary.
6. **Progressive enhancement.** The application remains useful with no OCR, no cloud model, and intermittent connectivity.

## System Architecture

### Container view

```mermaid
flowchart LR
    User[Reader] -->|HTTPS| Proxy[Reverse Proxy]
    Proxy --> Web[Next.js PWA]
    Proxy --> API[FastAPI API]

    Web <-->|REST + SSE/WebSocket| API
    API --> DB[(PostgreSQL)]
    API --> Redis[(Redis)]
    API --> Objects[(S3-compatible Object Storage)]
    API -->|enqueue| Queue[Celery Queue]
    Queue --> Worker[Celery Worker]

    Worker --> DB
    Worker --> Redis
    Worker --> Objects
    Worker --> Extractors[Document Extractors + OCR]
    Worker --> NLP[spaCy + Transformers]
    Worker --> Models[Model Provider Gateway]

    Models --> Cloud[Cloud LLM APIs]
    Models --> Local[Local Model Runtime]

    API --> Telemetry[Metrics + Logs + Traces]
    Worker --> Telemetry
    Web --> Telemetry
```

### Core technology choices

| Layer | Baseline | Why |
| --- | --- | --- |
| Web | Next.js, React, TypeScript, Tailwind CSS | PWA support, strong typing, accessible component ecosystem, server/client rendering options |
| Client state | Zustand plus TanStack Query | Zustand for session/UI state; query cache for server state and offline mutations |
| API | FastAPI, Python, Pydantic | Typed contracts, async I/O, strong fit with NLP/document tooling |
| Primary data | PostgreSQL | Transactions, relational integrity, JSONB for versioned structured payloads, full-text options |
| Cache/coordination | Redis | Celery broker/result coordination, rate limits, short-lived state, distributed locks |
| Async execution | **Celery** | Mature retries, routing, scheduling, task observability, and separate resource queues |
| Object storage | S3-compatible service; MinIO locally | Original files, extraction artifacts, OCR pages, exports, and model outputs |
| NLP | spaCy and selected Hugging Face transformers | Deterministic linguistic features locally; replaceable task-specific models |
| AI | Provider abstraction over cloud APIs and/or local models | Avoid provider lock-in and enforce policy, budgets, and data boundaries centrally |
| Edge | Caddy, Traefik, or Nginx | TLS, compression, request limits, and routing |
| Local orchestration | Docker Compose | Reproducible onboarding without requiring Kubernetes |

**Why Celery instead of RQ:** RQ is excellent for a small Python queue, but document extraction, OCR, enrichment, scheduled retention work, retries, priorities, and CPU/GPU routing quickly require richer workflow controls. Celery adds operational complexity; that tradeoff is accepted because the target platform is a multi-stage production system. A simpler deployment may substitute RQ behind an internal job interface, but should not expose queue-specific concepts in the domain layer.

## Architecture Boundaries

The platform follows modular/hexagonal boundaries so framework and provider choices remain replaceable.

### Web modules

- **Library:** upload, organize, search, tag, archive, and delete documents.
- **Reader:** traditional and RSVP presentation with shared position tracking.
- **Trainer:** calibration, exercises, goals, session controls, and feedback.
- **Learning:** quizzes, flashcards, review queue, and explanations.
- **Insights:** trends, experiments, session comparisons, and data export.
- **Settings:** privacy, model policy, accessibility, locale, and retention.

### Backend modules

- **Identity and access:** accounts, sessions, roles, tenant boundaries, consent.
- **Documents:** metadata, ownership, upload lifecycle, versioning, deletion.
- **Ingestion:** validation, extraction, OCR, canonicalization, deduplication.
- **Content:** canonical nodes, source spans, tokens, annotations, search.
- **Enrichment:** NLP features, model jobs, prompts, citations, quality status.
- **Reading:** sessions, positions, events, timing plans, reader preferences.
- **Adaptation:** calibration, policy evaluation, bounded parameter changes.
- **Assessment:** question banks, attempts, scoring, confidence, review items.
- **Analytics:** aggregates, experiments, recommendations, exports.
- **Platform:** jobs, storage, notifications, observability, policy, auditing.

Dependencies point inward toward domain contracts. Extractors, model providers, storage clients, and Celery tasks are adapters. Domain services do not import HTTP handlers, ORM sessions, or provider SDKs directly.

## Document Ingestion

### Supported input formats

| Format | Primary extraction path | Notes |
| --- | --- | --- |
| PDF | PyMuPDF or pypdf; OCR fallback | Preserve page anchors, headings where detectable, columns, footnotes, and reading order |
| DOCX | `python-docx` | Preserve headings, lists, tables, links, notes, and paragraph order |
| EPUB | `ebooklib` plus HTML parser | Preserve spine order, chapters, navigation, metadata, and internal links |
| Markdown | CommonMark-compatible parser | Preserve heading hierarchy, lists, code, links, tables, and front matter policy |
| TXT | Encoding detection plus plain-text parser | Normalize encoding and infer paragraphs conservatively |
| HTML | `selectolax` or Beautiful Soup with sanitization | Remove scripts/navigation noise and preserve semantic content and links |

### Pipeline

```mermaid
flowchart TD
    Upload[Upload or Import] --> Gate[Size, Type, Signature, Quota Checks]
    Gate --> Scan[Malware Scan + Archive Safety]
    Scan --> Hash[Streaming Content Hash]
    Hash --> Duplicate{Known content?}
    Duplicate -->|Yes| Reuse[Reuse allowed extraction artifact]
    Duplicate -->|No| Store[Store immutable original]
    Reuse --> Register[Create user document/version]
    Store --> Extract[Format-specific extraction]
    Extract --> Quality{Usable text?}
    Quality -->|No, PDF image pages| OCR[OCR selected pages]
    Quality -->|Yes| Structure[Recover structure and source spans]
    OCR --> Structure
    Structure --> Normalize[Canonical nodes + enriched Markdown]
    Normalize --> Tokenize[Sentences, semantic chunks, RSVP tokens]
    Tokenize --> Validate[Integrity and quality gates]
    Validate --> Index[Persist + search index]
    Index --> Enrich[Optional NLP/LLM enrichment]
    Enrich --> Ready[Ready for reading]

    Gate -.-> Failed[Rejected or failed with safe error]
    Scan -.-> Failed
    Extract -.-> Failed
    Validate -.-> Failed
```

### Upload and validation controls

Never trust the filename or client-provided MIME type.

- Stream uploads directly to quarantine storage; do not buffer entire files in API memory.
- Enforce tenant quotas, per-file limits, page limits, decompressed-size limits, and processing timeouts.
- Validate magic bytes, declared type, extension, and parser result together.
- Scan uploads with a maintained malware scanner before parsing.
- Treat DOCX and EPUB as untrusted ZIP containers:
  - limit entry count and nesting depth;
  - reject absolute paths, path traversal, symlinks, and overlapping entries;
  - cap compression ratio and total expanded bytes;
  - terminate on decompression or CPU budgets to mitigate ZIP bombs.
- Disable external entity resolution, remote resource fetching, macros, and embedded executable content.
- Parse in isolated worker containers with read-only filesystems, resource limits, no cloud credentials, and no network unless explicitly required.
- Store user-visible errors as stable codes with safe messages; keep sensitive parser details in restricted logs.

### PDF and OCR handling

PDF extraction is probabilistic because a PDF describes visual placement, not semantic reading order.

1. Extract page text with bounding boxes and font information.
2. Detect columns, headers, footers, repeated page furniture, and likely headings.
3. Measure page text coverage and character quality.
4. OCR only pages below configured thresholds, rather than automatically OCRing the whole file.
5. Preserve the original page number and bounding box for each extracted span.
6. Flag uncertain reading order and low-confidence OCR for user correction.

OCR engines can include Tesseract for a local baseline and a policy-approved managed service for difficult layouts. The provider must be selected by deployment policy because managed OCR may transfer document content outside the deployment.

### Canonical content representation

Each parser produces the same versioned intermediate model rather than writing directly to Markdown:

```json
{
  "schema_version": "1.0",
  "document_id": "doc_example",
  "language": "en",
  "nodes": [
    {
      "id": "node_001",
      "type": "heading",
      "level": 1,
      "text": "Example chapter",
      "source": {"page": 3, "start": 120, "end": 135},
      "confidence": 0.98
    },
    {
      "id": "node_002",
      "type": "paragraph",
      "text": "Canonical Unicode text...",
      "source": {"page": 3, "start": 136, "end": 230},
      "confidence": 0.94
    }
  ]
}
```

The representation supports headings, paragraphs, lists, list items, quotations, code blocks, tables, images/alt text, footnotes, page breaks, and unsupported-block placeholders. From it the system derives:

- **Enriched Markdown** for export, human inspection, and LLM context.
- **Source spans** for traceable citations and “open in document” navigation.
- **Sentence and token streams** for RSVP timing.
- **Searchable text** with normalized and original forms.

Normalization includes Unicode normalization, line-break repair, dehyphenation with confidence, whitespace cleanup, repeated-header removal, language detection, structural validation, and stable identifiers. It must preserve original text alongside transformed text whenever a lossy operation occurs.

### Deduplication and versions

- Compute a streaming SHA-256 content hash for exact duplicates.
- Optionally calculate a privacy-scoped normalized-text fingerprint for near duplicates.
- Deduplicate extraction artifacts only within policy-compatible tenant boundaries.
- Never merge user metadata, annotations, permissions, or progress merely because bytes match.
- A replacement upload creates a new immutable document version and a mapping attempt between old and new content nodes.

### Job lifecycle

Recommended statuses:

`created -> uploading -> quarantined -> queued -> extracting -> normalizing -> indexing -> enriching -> ready`

Terminal or exceptional states:

- `rejected`: policy or safety check failed; not retried.
- `failed`: processing failed after retry policy; user may retry if safe.
- `partial`: readable core content exists, but an optional step failed.
- `cancelled`: user or administrator cancelled processing.
- `deleted`: source and derived artifacts are pending or confirmed deletion.

Each transition is idempotent, timestamped, and correlated with a job ID. Retries use exponential backoff with jitter and a maximum attempt count. Poison documents go to a dead-letter workflow for safe inspection rather than infinite retries.

## NLP and LLM Enrichment

AI enrichment is optional and asynchronous. Users can read a document as soon as deterministic extraction and tokenization succeed.

### Capabilities

- Detect or refine chapter and section boundaries.
- Produce document, chapter, and section summaries.
- Extract key concepts and their supporting source spans.
- Estimate linguistic difficulty and explain contributing features.
- Identify potentially unfamiliar vocabulary and generate contextual definitions.
- Generate source-grounded comprehension questions and explanations.
- Generate flashcard candidates with evidence and review status.
- Suggest semantic chunks and pause boundaries for the RSVP engine.

### Deterministic NLP first

Use spaCy and task-specific transformer models for features such as sentence segmentation, parts of speech, named entities, dependency depth, lexical frequency, and language identification. Prefer deterministic or reproducible models when they meet the need. Reserve generative models for tasks that benefit from synthesis.

### Model provider abstraction

All generative work passes through a `ModelGateway` contract:

```text
generate(task, structured_input, policy, budget, trace_context)
  -> output + usage + model_identity + safety_metadata
```

Adapters may target cloud APIs, a self-hosted inference service, or local models. The gateway owns:

- tenant and document privacy policy checks;
- provider routing and fallback eligibility;
- timeout, retry, concurrency, and token budgets;
- redaction rules and context minimization;
- structured output validation;
- usage metering and cost ceilings;
- model, prompt, and schema version capture;
- provider-specific safety metadata normalization.

| Approach | Advantages | Tradeoffs |
| --- | --- | --- |
| Cloud model | Strong capability, low infrastructure burden | Data leaves deployment boundary, variable cost/latency, provider dependency |
| Self-hosted model service | Central governance and predictable data boundary | GPU operations, capacity planning, model maintenance |
| On-device/local model | Maximum document locality and offline potential | Hardware variance, smaller models, slower inference, packaging complexity |

### Prompt and output lifecycle

Store the following for every enrichment artifact:

- task type and input content IDs, not only a copied text blob;
- prompt template ID and immutable version;
- model provider, model identifier, and parameters;
- output schema version;
- token/compute usage and latency;
- grounding source span IDs;
- automated validation results;
- human/user feedback and moderation state;
- supersession relationship when regenerated.

Do not expose hidden chain-of-thought. Store concise, user-facing rationales and provenance instead.

### Grounding and quality gates

Generated content is never assumed correct. Apply task-specific gates:

1. Validate output against a strict JSON schema.
2. Require citations to valid source spans for factual questions, answers, definitions, and key concepts.
3. Reject citations that do not support the claim or point outside the authorized document version.
4. Detect duplicates, answer leakage, malformed choices, and questions that cannot be answered from the source.
5. Use deterministic heuristics or a separately versioned evaluator where appropriate.
6. Mark outputs as `draft`, `accepted`, `rejected`, or `needs_review`.
7. Let users report incorrect or ambiguous content and fall back to the cited source.

Model-based evaluation is itself fallible. It supplements, not replaces, schema checks, source verification, sampled human review, and product measurements.

### Privacy and cost controls

- Default to sending the smallest source window needed for the task.
- Honor a per-tenant/provider allowlist and a per-document “local only” flag.
- Do not use customer documents for model training unless the user gives explicit, revocable consent and the provider contract supports it.
- Cache only where policy, model version, prompt version, and content hash match.
- Enforce budgets per tenant, user, document, and task type.
- Make expensive features opt-in or queue them at lower priority.
- Show which provider processed a document and allow AI artifacts to be deleted independently.

## Adaptive RSVP Engine

The RSVP engine has two responsibilities: render content with stable timing and adapt carefully from observed outcomes. Timing calculations belong in a deterministic library shared by web workers and tests; adaptation policy belongs in a versioned backend service.

### Presentation model

- Display one word or semantic chunk at a time.
- Align a word’s **Optimal Recognition Position (ORP)** to a stable focal point.
- Visually emphasize the ORP without relying on color alone.
- Use a Web Worker and monotonic clock to reduce main-thread timing drift.
- Accumulate scheduling error instead of resetting the clock after each frame.
- Pause when the tab is hidden, focus is lost, the buffer underruns, or timing drift exceeds a threshold.
- Allow pause, resume, short rewind, sentence rewind, speed adjustment, and instant traditional-view switching.

An ORP heuristic can start near the first third of a word and be refined through usability testing. It is a display heuristic, not a universal cognitive law.

### Semantic chunks

Single-word display is simple but can damage phrase context. The tokenizer may group short, tightly connected words while preserving:

- sentence boundaries;
- punctuation and quotations;
- numbers, dates, units, and abbreviations;
- named entities and multiword terms;
- mathematical or code fragments as atomic/special blocks;
- maximum character and estimated-duration limits.

Users can disable chunking. The original token-to-source mapping remains stable across chunking strategies.

### Timing formula

Let the base duration for token or chunk `i` be:

```text
base_ms = 60,000 / target_wpm
duration_i = clamp(base_ms * word_equivalents_i * factor_i, min_ms, max_ms)
```

Where the combined factor is a bounded product or weighted sum of interpretable features:

```text
factor_i =
  punctuation_weight
  * boundary_weight
  * length_weight
  * number_weight
  * vocabulary_weight
  * difficulty_weight
```

Examples:

- commas add a small pause; sentence and paragraph boundaries add larger pauses;
- long words receive additional display time;
- numbers, dates, formulas, and unfamiliar abbreviations receive additional time;
- user-marked unknown vocabulary receives additional time;
- low-confidence parsing or complex sections can trigger conservative pacing.

All weights are configuration, versioned with the session plan, and clamped. Avoid stacking unbounded penalties. The UI can explain a pause with messages such as “slower at sentence boundary” or “extra time for an unfamiliar term.”

### Calibration

Calibration should use multiple short passages with questions rather than a single top-speed trial:

1. Establish a comfortable baseline in traditional and RSVP views.
2. Present passages at several bounded speeds in randomized or counterbalanced order.
3. Collect comprehension, confidence, perceived effort, fatigue, pause, and rewind signals.
4. Recheck after a delay to distinguish immediate comprehension from retention.
5. Estimate a useful speed range rather than one permanent number.
6. Recalibrate when language, content type, accessibility setting, or performance changes materially.

### Adaptation signals

Useful signals include:

- quiz accuracy and answer confidence;
- delayed recall or flashcard outcome;
- voluntary pauses and rewinds;
- manual speed changes;
- abandon/resume behavior;
- perceived difficulty and fatigue ratings;
- chunk type, linguistic difficulty, language, and content domain;
- timing drift and device performance, which must not be mistaken for reader difficulty.

### Control loop and guardrails

Adaptation is a constrained controller, not an unrestricted optimizer.

- Change speed only after enough evidence; avoid reacting to one wrong answer.
- Apply small bounded steps and cooldown periods.
- Decrease speed faster than increasing it when comprehension or fatigue crosses safety thresholds.
- Never auto-increase during a user-designated study section or after explicit “too fast” feedback.
- Keep global preferences separate from content-specific/session-specific adjustments.
- Maintain a stable control group or experiment framework before claiming an adaptive policy works.
- Provide a “why this changed” explanation and one-click undo.
- Allow fixed-speed mode and complete adaptation disablement.
- Version every policy and store the parameters used for reproducibility.

## Training, Comprehension, and Retention

### Training plans

A training plan combines a user goal, schedule, reading mode, content selection, and measurable guardrails. Examples include:

- build comfort at a slightly higher pace while maintaining comprehension;
- study a technical chapter with vocabulary assistance;
- practice rapid skimming followed by traditional review;
- improve retention through source-linked spaced repetition.

Plans use progressive overload conservatively. Missing a session does not trigger punitive pacing or misleading streak pressure.

### Comprehension checks

Question types may include multiple choice, short answer, ordering, concept matching, and “find evidence in the source.” Separate question generation from scoring:

- objective items use deterministic answer keys where possible;
- open answers use rubric-based evaluation with uncertainty and user appeal;
- questions carry difficulty, concept, source spans, generator version, and quality state;
- scores should account for question quality and confidence, not only correctness;
- users can reveal the cited passage and challenge an answer.

### Spaced repetition

Flashcard candidates become review items only after automated validation or user acceptance. Store the scheduling algorithm and parameters explicitly. A baseline can use a modern open algorithm such as FSRS, but the scheduler is an adapter and must be replaceable.

Review items link back to document version and source spans. If a source version changes, mark affected items for remapping or review rather than silently keeping stale evidence.

## Statistics and Metrics

Display raw measures alongside derived scores so users can understand what changed.

### Suggested measures

- Presented and effective WPM, including pause policy.
- Comprehension accuracy, confidence, and question coverage.
- Immediate recall and delayed retention.
- Pause, rewind, abandon, and manual speed-change rates.
- Self-reported effort and fatigue.
- Time on task and active reading time.
- Performance by document, language, mode, difficulty band, and device class.
- Calibration interval and uncertainty.
- Flashcard recall probability and due workload.

### Product-defined Reading Effectiveness Score

The platform may expose a composite **Reading Effectiveness Score (RES)** for product feedback:

```text
RES = normalized_speed
      * comprehension_factor
      * retention_factor
      * fatigue_penalty
```

**RES is a product-defined metric, not a recognized scientific standard.** Its formula, normalization population, missing-data behavior, and version must be visible. It must never replace the underlying measures or be marketed as a validated assessment without appropriate independent evidence.

### Analytics cautions

- Do not compare users without accounting for language, document difficulty, question quality, and accessibility needs.
- Label low-sample estimates and confidence ranges.
- Separate device/browser timing failures from human performance.
- Treat correlations as exploratory, not causal.
- Give users export and deletion controls for their analytics data.

## Data Model

The relational model keeps immutable content/version records separate from mutable user activity.

```mermaid
erDiagram
    TENANT ||--o{ USER : contains
    USER ||--o{ DOCUMENT : owns
    DOCUMENT ||--|{ DOCUMENT_VERSION : has
    DOCUMENT_VERSION ||--o{ CONTENT_NODE : contains
    CONTENT_NODE ||--o{ CONTENT_TOKEN : tokenizes
    DOCUMENT_VERSION ||--o{ INGESTION_JOB : processes
    DOCUMENT_VERSION ||--o{ ENRICHMENT_ARTIFACT : enriches
    USER ||--o{ READING_SESSION : starts
    DOCUMENT_VERSION ||--o{ READING_SESSION : read_in
    READING_SESSION ||--o{ READING_EVENT : records
    READING_SESSION ||--o{ ASSESSMENT_ATTEMPT : measures
    DOCUMENT_VERSION ||--o{ QUESTION : grounds
    QUESTION ||--o{ ASSESSMENT_ATTEMPT : answered_by
    USER ||--o{ REVIEW_ITEM : studies
    ENRICHMENT_ARTIFACT ||--o{ REVIEW_ITEM : proposes
    USER ||--o{ CALIBRATION_PROFILE : has
    USER ||--o{ ANNOTATION : creates
    CONTENT_NODE ||--o{ ANNOTATION : anchors
```

### Key tables

| Table | Important fields |
| --- | --- |
| `tenants` | `id`, name, policy, retention settings, created timestamp |
| `users` | `id`, tenant ID, locale, timezone, accessibility preferences, consent versions |
| `documents` | `id`, owner/tenant, title, status, visibility, active version ID |
| `document_versions` | `id`, document ID, content hash, format, schema version, language, object keys, created timestamp |
| `content_nodes` | version ID, stable node ID, parent/order, type, normalized/original text, source span, confidence |
| `content_tokens` | node ID, ordinal, text, lemma/features, source offsets, word equivalent |
| `ingestion_jobs` | version ID, state, stage, progress, error code, attempt count, timestamps, trace ID |
| `enrichment_artifacts` | version ID, type, payload, status, prompt/model/schema versions, citations, usage |
| `reading_sessions` | user/version, mode, view, timing/adaptation policy versions, start/end, summary |
| `reading_events` | session ID, sequence, client timestamp, server receipt, type, token position, payload |
| `calibration_profiles` | user, language/domain, estimated range, uncertainty, evidence window, policy version |
| `questions` | version, concept, type, prompt/options/key, source spans, generator, quality status |
| `assessment_attempts` | user/session/question, response, score, confidence, evaluator version, timestamp |
| `review_items` | user, source link, prompt/answer, scheduler state, due time, quality status |
| `annotations` | user, node/source anchor, kind, content, visibility, timestamps |
| `audit_events` | actor, action, resource, outcome, policy context, timestamp, request/trace ID |

Use UUID/ULID-style opaque identifiers externally. Apply row-level tenant filters in the application and, where appropriate, PostgreSQL row-level security as defense in depth. Large event streams may be partitioned by time and tenant.

## API Design

Expose a versioned REST API for commands and resources. Use Server-Sent Events (SSE) for one-way job/session updates and WebSocket only for genuinely bidirectional, low-latency collaboration or live coaching.

### Representative endpoints

```text
POST   /api/v1/uploads                         Create a resumable upload
PUT    /api/v1/uploads/{upload_id}/parts/...   Upload a part directly to object storage
POST   /api/v1/uploads/{upload_id}/complete    Finalize and enqueue validation

GET    /api/v1/documents                       List authorized documents
GET    /api/v1/documents/{document_id}         Get metadata and processing state
GET    /api/v1/documents/{document_id}/content Read canonical content by range
POST   /api/v1/documents/{document_id}/retry   Retry an eligible failed stage
DELETE /api/v1/documents/{document_id}         Request deletion

POST   /api/v1/reading-sessions                Start a session with a timing plan
PATCH  /api/v1/reading-sessions/{session_id}   Save position or close a session
POST   /api/v1/reading-sessions/{session_id}/events
GET    /api/v1/reading-sessions/{session_id}/plan

POST   /api/v1/calibrations                    Start calibration
POST   /api/v1/calibrations/{id}/responses     Submit feedback/check results
GET    /api/v1/calibration-profiles/current

GET    /api/v1/questions                       Query authorized question bank
POST   /api/v1/assessment-attempts             Submit an answer and confidence
GET    /api/v1/reviews/due                     Get due spaced-repetition items
POST   /api/v1/reviews/{item_id}/grade         Record recall outcome

POST   /api/v1/enrichments                     Request allowed enrichment
GET    /api/v1/enrichments/{artifact_id}        Get result, provenance, and citations
POST   /api/v1/enrichments/{artifact_id}/feedback

GET    /api/v1/insights/overview               Aggregated user metrics
POST   /api/v1/exports                         Request portable data export
```

### API conventions

- Publish OpenAPI schemas generated from typed contracts.
- Use cursor pagination for libraries, events, and review queues.
- Support `Idempotency-Key` on creation and completion commands.
- Use `ETag`/`If-Match` or explicit versions for mutable resources.
- Return stable machine-readable error codes and a request ID.
- Do not reveal resource existence across tenant boundaries.
- Negotiate content ranges for large canonical documents.
- Rate-limit by authenticated principal, tenant, route cost, and IP where appropriate.

### Events and realtime updates

Example SSE stream:

```text
GET /api/v1/events?topics=document:doc_example,job:job_example

event: job.progress
id: 1842
data: {"job_id":"job_example","stage":"normalizing","progress":62}

event: document.ready
id: 1843
data: {"document_id":"doc_example","version_id":"ver_example"}
```

Events include a monotonically increasing stream ID so clients can reconnect with `Last-Event-ID`. The server sends heartbeats, applies authorization per topic, and never treats SSE as the source of truth; clients refetch the resource after reconnect or gaps.

For RSVP playback, the server sends a versioned timing plan, not one network message per word. Playback remains local and resilient to network jitter. Clients batch interaction events with sequence numbers; the API deduplicates and orders them.

## Repository Structure

```text
.
├── apps/
│   ├── web/                         # Next.js PWA
│   │   ├── app/                     # Routes and layouts
│   │   ├── components/              # Accessible UI components
│   │   ├── features/                # Library, reader, trainer, learning, insights
│   │   ├── lib/                     # API client, offline sync, telemetry
│   │   ├── workers/                 # RSVP scheduler and background client work
│   │   └── public/                  # Manifest and static assets
│   └── api/                         # FastAPI application
│       ├── app/
│       │   ├── domain/              # Entities, policies, domain services
│       │   ├── application/         # Use cases and ports
│       │   ├── adapters/            # DB, storage, model, extractor adapters
│       │   ├── api/                 # HTTP/SSE/WebSocket transport
│       │   ├── workers/             # Celery tasks and queue routing
│       │   └── settings/            # Validated configuration
│       ├── migrations/              # Alembic migrations
│       └── tests/
├── packages/
│   ├── contracts/                   # Generated/shared API types and schemas
│   ├── rsvp-engine/                 # Deterministic TypeScript timing library
│   ├── design-system/               # Tokens and reusable accessible UI
│   └── test-fixtures/                # Safe synthetic documents
├── services/
│   ├── model-gateway/                # Optional separate inference gateway
│   └── ocr/                          # Optional isolated OCR service
├── infra/
│   ├── compose/                      # Local/production Compose overlays
│   ├── proxy/                        # Reverse-proxy configuration
│   ├── kubernetes/                   # Optional scale-out manifests/charts
│   └── observability/                # Dashboards, alerts, collector config
├── docs/
│   ├── architecture/
│   ├── operations/
│   ├── privacy/
│   └── decisions/                    # Architecture decision records
├── scripts/                          # Bootstrap, seed, export, maintenance
├── .env.example
├── compose.yaml
├── Makefile
└── README.md
```

## Configuration

Use validated configuration with explicit defaults. The example contains placeholders only.

```dotenv
# Application
APP_ENV=development
APP_BASE_URL=http://localhost:8080
API_BASE_URL=http://localhost:8080/api
APP_SECRET=<generate-a-long-random-value>
ENCRYPTION_KEY=<generate-a-dedicated-encryption-key>

# PostgreSQL
POSTGRES_DB=rsvp
POSTGRES_USER=rsvp
POSTGRES_PASSWORD=<local-database-password>
DATABASE_URL=postgresql+asyncpg://rsvp:<local-database-password>@postgres:5432/rsvp

# Redis and Celery
REDIS_URL=redis://redis:6379/0
CELERY_BROKER_URL=redis://redis:6379/1
CELERY_RESULT_BACKEND=redis://redis:6379/2

# S3-compatible object storage
OBJECT_STORAGE_ENDPOINT=http://minio:9000
OBJECT_STORAGE_REGION=local
OBJECT_STORAGE_BUCKET=rsvp-private
OBJECT_STORAGE_ACCESS_KEY=<local-access-key>
OBJECT_STORAGE_SECRET_KEY=<local-secret-key>
OBJECT_STORAGE_FORCE_PATH_STYLE=true

# Authentication
AUTH_ISSUER=http://localhost:8080
AUTH_AUDIENCE=rsvp-web
SESSION_COOKIE_SECURE=false

# Model policy: disabled | local | cloud | hybrid
MODEL_MODE=disabled
MODEL_PROVIDER=<provider-name-or-empty>
MODEL_NAME=<model-identifier-or-empty>
MODEL_API_KEY=<provider-api-key-or-empty>
MODEL_DAILY_BUDGET_USD=0
LOCAL_MODEL_BASE_URL=http://model-runtime:8001

# Ingestion limits
UPLOAD_MAX_BYTES=52428800
ARCHIVE_MAX_EXPANDED_BYTES=209715200
ARCHIVE_MAX_ENTRIES=10000
PDF_MAX_PAGES=2000
OCR_ENABLED=false
MALWARE_SCAN_ENABLED=true

# Observability
LOG_LEVEL=INFO
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
ERROR_REPORTING_DSN=<optional-dsn-or-empty>
```

For production, inject secrets from a secret manager. Do not bake `.env` files into images, share credentials across services, or reuse `APP_SECRET` as an encryption key.

## Local Development

### Useful commands

```bash
make bootstrap        # Check tools, create local buckets, install/build dependencies
make up               # Start the stack
make down             # Stop the stack without deleting data
make logs             # Follow application logs
make migrate          # Apply database migrations
make migration name="add_reading_events"
make seed             # Load synthetic development fixtures
make lint             # Run format and static checks
make typecheck        # Type-check TypeScript and Python
make test             # Run unit and integration tests
make test-e2e         # Run browser acceptance tests
make test-smoke       # Validate the running stack
make clean-data       # Destructive: remove local volumes after confirmation
```

### Database migrations

Use Alembic for PostgreSQL schema migrations. Every migration must:

- be reviewed with its downgrade or explicit irreversibility rationale;
- avoid long blocking table rewrites on production-sized data;
- separate schema expansion, data backfill, and constraint enforcement when needed;
- be tested against both an empty database and a recent production-shaped snapshot.

Seed data must be synthetic or redistributable. Do not include uploaded documents, real user analytics, or API credentials.

## Testing Strategy

### Test pyramid

- **Unit:** timing formula, chunking, ORP, adaptation bounds, scoring, policy decisions, canonical model transforms.
- **Property-based:** token/source round trips, duration bounds, Unicode handling, archive validation, event idempotency.
- **Parser fixtures:** representative and adversarial PDF, DOCX, EPUB, Markdown, TXT, and HTML samples.
- **Contract:** OpenAPI clients, model provider adapters, object storage, OCR, and event schemas.
- **Integration:** PostgreSQL/Redis/Celery workflows, retries, cancellation, deletion, and deduplication.
- **End-to-end:** upload through reading, view switching, calibration, assessment, offline resume, and export/delete.
- **Accessibility:** automated checks plus keyboard, screen reader, zoom, reduced motion, and high-contrast manual testing.
- **Security:** dependency/image scanning, SAST, authorization tests, malicious archives, parser sandbox escape checks.
- **Performance:** worker resource limits, large document behavior, timing drift, event ingestion, and backpressure.

Golden parser outputs are versioned deliberately. A golden update must be reviewed as a behavior change, not accepted automatically.

### RSVP timing tests

Browser tests should compare planned versus observed presentation timestamps under idle and stressed main-thread conditions. CI assertions must tolerate environment variance while still catching systematic drift. Device telemetry should be aggregated by capability class, not used to blame a reader for dropped frames.

## Observability and Operations

### Telemetry

- Structured JSON logs with request, trace, tenant, job, and document-version identifiers.
- OpenTelemetry traces across API, Celery, storage, OCR, and model calls.
- Metrics for HTTP latency/errors, queue depth/age, task retries, extraction duration, OCR pages, model usage/cost, SSE connections, and timing-plan failures.
- Audit events for authentication, authorization, exports, deletions, policy changes, and administrator access.

Never log document text, answers, tokens, credentials, signed URLs, or raw model prompts by default. Apply log field allowlists and redaction before export.

### Operational targets

Define service-level objectives from observed product needs rather than inventing performance promises. Candidate indicators include API availability, document time-to-readable by size/format, queue age, job success rate, and event ingestion durability. Alert on user impact and sustained backlog, not every retry.

### Failure handling

- Core reading continues if enrichment or the model provider fails.
- A failed optional artifact is visible as partial, not a failed document.
- Circuit breakers prevent repeated calls to unhealthy OCR/model providers.
- Worker queues are isolated by resource class: extraction, OCR, NLP, generation, and maintenance.
- Runbooks cover stuck jobs, dead letters, storage inconsistency, model cost spikes, and deletion failures.

## Security and Privacy

### Threat model highlights

Uploaded documents, generated HTML/Markdown, archive containers, model outputs, and client events are untrusted input. Major risks include parser exploits, malware, decompression bombs, stored XSS, cross-tenant access, prompt injection, SSRF, credential leakage, abusive model cost, and incomplete deletion.

### Controls

- TLS in transit; managed encryption at rest for databases and object storage.
- Short-lived sessions/tokens, secure cookies, CSRF protection where applicable, and strong password/OIDC policy.
- Server-side authorization on every resource and event subscription.
- Strict content security policy and sanitization of HTML and enriched Markdown.
- No remote URL fetching from documents unless routed through an allowlisted, isolated fetcher with DNS/IP protections.
- Separate parser and OCR sandboxes with least privilege, resource limits, and minimal network access.
- Signed object URLs with short lifetimes and content-disposition controls.
- Dependency pinning, provenance checks, SBOM generation, image scanning, and regular patching.
- Rate, concurrency, storage, and model-cost limits per tenant.
- Prompt-injection defense: document text is data, never trusted instructions; tools and retrieval scopes are policy-bound outside the prompt.
- Immutable audit trails with restricted access and retention limits.

### Data lifecycle

- Define retention separately for originals, derived content, telemetry, backups, and audit records.
- User deletion starts a tracked workflow across database, object storage, search indexes, caches, derived AI artifacts, and scheduled backups.
- Exports use a portable, documented schema and expire automatically.
- Minimize collected data and allow optional analytics to be disabled.
- Document subprocessors, data regions, model-provider behavior, and consent changes.
- Conduct the legal/security review appropriate to deployment jurisdiction and audience; this README is not legal advice.

## Accessibility and Inclusive Design

RSVP can be uncomfortable or unsuitable for some readers. Traditional reading must remain a first-class experience.

- Full keyboard controls with remappable shortcuts and no focus traps.
- Pause is always immediate and visually obvious.
- Respect reduced-motion preferences; avoid flashing and abrupt animation.
- Configurable font family, size, weight, line spacing, contrast, focal marker, and chunk size.
- Do not convey ORP, progress, errors, or scores through color alone.
- Screen-reader-compatible navigation and a non-timed alternative for all content.
- Adjustable countdowns and no essential interaction dependent on precise motor timing.
- Accessibility preferences sync independently from adaptation data.
- Test with representative users; automated conformance checks are necessary but insufficient.

## Localization

UI localization and linguistic processing are separate concerns.

- Store UI messages in ICU-compatible catalogs with pluralization and locale-aware number/date formatting.
- Support left-to-right and right-to-left layouts from the design system.
- Version tokenizers, sentence rules, word-frequency lists, voices, and question prompts per language.
- Calibrate separately by language and script; do not transfer WPM assumptions blindly.
- Define a display-rate unit for scripts where whitespace-delimited “words” are not meaningful.
- Record document language confidence and allow correction.

## Offline PWA and Synchronization

### Offline capabilities

- Cache the application shell and explicitly downloaded document ranges.
- Allow traditional and RSVP reading from encrypted-at-rest browser storage where supported.
- Queue positions, annotations, reading events, and assessment attempts locally.
- Keep AI generation, heavy OCR, and initial protected-document ingestion online unless a local runtime exists.

### Sync rules

- Every mutation has a client-generated ID and monotonic per-device sequence.
- The server deduplicates retried batches.
- Reading position resolves to the furthest confirmed canonical token unless the user explicitly chose an earlier bookmark.
- Annotations use version checks and surface conflicts rather than silent overwrites.
- Session events are append-only; summaries are recomputed after late events.
- The client shows offline, syncing, conflict, and failed states clearly.
- Logout or remote device revocation removes local protected content when the app next receives the command; document the limitations of offline revocation.

Service workers must be versioned carefully. Do not cache authenticated API responses indiscriminately, and never place bearer tokens in cache keys or URLs.

## Deployment

### Small single-host deployment

A production-oriented Compose deployment can run:

- reverse proxy;
- web and API containers;
- one general worker and one OCR worker;
- PostgreSQL and Redis with persistent volumes;
- S3-compatible storage or an external managed bucket;
- telemetry collector.

This is appropriate for private pilots when backups, TLS, monitoring, resource limits, and update procedures are configured. It is not automatically highly available.

### Managed scale-out deployment

- Deploy stateless web/API replicas behind a load balancer.
- Use managed PostgreSQL, Redis, and object storage.
- Scale Celery workers independently by queue and resource requirement.
- Place OCR and local-model workloads on dedicated CPU/GPU nodes.
- Use autoscaling based on queue age and resource saturation, with cost caps.
- Run migrations as a controlled release job, not concurrently in every API replica.
- Use multiple availability zones only after the data layer and operations model support them.

Kubernetes is optional, not a prerequisite. Adopt it when operational requirements justify its complexity.

### Backup and recovery

- Encrypt and regularly test PostgreSQL backups and point-in-time recovery.
- Version or replicate object storage according to retention policy.
- Back up configuration metadata, not runtime secrets in plaintext.
- Test restore into an isolated environment and verify content-to-object consistency.
- Document recovery-point and recovery-time objectives based on product requirements.

## Scalability Strategy

1. Keep API instances stateless; move long work to queues.
2. Stream uploads directly to object storage.
3. Route jobs by resource class and apply per-tenant fairness.
4. Make every task idempotent and checkpoint multi-stage work.
5. Cache immutable content ranges and versioned enrichment artifacts.
6. Partition high-volume reading events and aggregate them asynchronously.
7. Batch model calls only when privacy and latency policy allow it.
8. Apply backpressure before queues threaten database or provider capacity.
9. Measure before introducing search clusters, event buses, or microservices.

The initial modular monolith plus isolated workers is deliberate. Splitting every module into a service too early increases deployment, consistency, and debugging costs without improving the learner experience.

## Roadmap

### Phase 1 — MVP: trustworthy reading foundation

- Account, tenant, and document library basics.
- Secure TXT, Markdown, HTML, DOCX, EPUB, and text-PDF ingestion.
- Canonical content model and enriched Markdown export.
- Traditional reader plus fixed-speed RSVP with ORP and punctuation pauses.
- Position sync, basic sessions, manual feedback, and Docker Compose setup.
- Core authorization, malware/ZIP protections, logging, and deletion path.

### Phase 2 — Core training and measurement

- Calibration flows and reading-mode profiles.
- Study, speed, comprehension, and learning modes.
- Deterministic question bank support and assessment attempts.
- Baseline insights for speed, comprehension, fatigue, pauses, and rewinds.
- Offline document download, event batching, and conflict-aware sync.
- Accessibility and localization foundations.

### Phase 3 — AI-assisted learning

- Model provider gateway and document privacy policies.
- Source-grounded summaries, concepts, vocabulary, quizzes, and flashcard candidates.
- Prompt/model/schema versioning, citations, feedback, and quality states.
- OCR fallback and structure confidence review.
- Cost budgets, provider dashboards, and local-model adapter.

### Phase 4 — Adaptive RSVP

- Semantic chunking and linguistic timing features.
- Bounded adaptation controller with explanations and undo.
- Language/domain-specific calibration profiles.
- Delayed retention measurement and spaced repetition.
- Controlled experiments comparing fixed and adaptive policies.

### Phase 5 — Scale and ecosystem

- Multi-tenant administration and advanced policy controls.
- Queue isolation, autoscaling, partitioned analytics, and mature SLOs.
- Team/classroom workflows with explicit privacy boundaries.
- Import/export integrations and a documented extension SDK.
- Independently evaluated learning and accessibility outcomes.

Roadmap items are proposals, not promises. Advance phases only after measuring reliability, privacy, accessibility, and learning value in the preceding phase.

## Non-Goals

- Diagnosing dyslexia, attention disorders, visual conditions, or any medical issue.
- Claiming that a high WPM or RES proves literacy, intelligence, or learning.
- Replacing the source document with an AI summary.
- Treating generated questions, answers, or definitions as automatically correct.
- Supporting arbitrary active content, macros, or scripts embedded in documents.
- Guaranteeing perfect reading order for every PDF layout.
- Making cloud AI mandatory for core reading.
- Starting with dozens of independently deployed microservices.
- Building collaborative editing or a full learning-management system in the first release.

## Key Tradeoffs

| Decision | Benefit | Cost / mitigation |
| --- | --- | --- |
| Modular monolith plus workers | Simple transactions and operations | Enforce module boundaries and extract services only with evidence |
| Celery | Mature workflows, retries, and routing | More operational surface than RQ; provide dashboards and queue runbooks |
| Canonical structured content | Stable reading, citations, and format independence | Parser complexity; retain originals and confidence metadata |
| Optional LLM enrichment | Useful synthesis without blocking reading | Quality, privacy, and cost risks; gateway policy and validation gates |
| Local playback timing | Resilient to network jitter | Device variability; Web Worker, drift monitoring, and graceful pause |
| Adaptive pacing | Personalization and potentially better balance | Can overfit or oscillate; bounded controller, transparency, fixed mode |
| Offline reading | Better access and continuity | Sync conflicts and device data exposure; explicit downloads and clear state |

## Definition of Ready for a Production Pilot

- [ ] Every supported format has normal, malformed, oversized, and adversarial fixtures.
- [ ] Upload, parsing, OCR, and generated content are isolated and resource-bounded.
- [ ] Cross-tenant authorization tests cover REST, SSE, object URLs, and background jobs.
- [ ] Core reading works with every model provider disabled.
- [ ] RSVP timing drift and fallback behavior are measured on representative devices.
- [ ] AI artifacts show provenance, citations, version, and report controls.
- [ ] Data export, deletion, retention, backup, and restore have been exercised end to end.
- [ ] Accessibility testing includes keyboard, screen reader, zoom, reduced motion, and contrast.
- [ ] Operational dashboards and runbooks cover queue, storage, database, OCR, and model failures.
- [ ] Product metrics distinguish speed, comprehension, retention, and fatigue.
- [ ] Any composite score is labeled product-defined and exposes its version and components.
- [ ] Privacy, security, and legal reviews match the intended audience and deployment regions.

## Suggested Next Step

Build Phase 1 as a vertical slice: upload one supported document, convert it into the canonical representation, render it in both traditional and fixed-speed RSVP views, switch views without losing position, and verify deletion. That slice validates the architecture’s hardest boundary—**source document to trustworthy reading experience**—before adding adaptive or generative complexity.
