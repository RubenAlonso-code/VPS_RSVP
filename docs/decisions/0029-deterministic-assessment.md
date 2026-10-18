# ADR 0029 — Deterministic comprehension assessment (F5-02)

## Context

VS3 needs comprehension measurement that works with AI disabled. The plan is explicit about the
honesty rules: every question must link to evidence, scoring must be reproducible, low-quality
questions must not silently count as reliable evidence, and open answers must never be scored with
false precision.

F4-06 shipped the quality model (`quality_state`) and ADR 0024/0026 established that spans are
first-class: anything derived points back at the exact original bytes. Assessment reuses both: a
question's evidence is a canonical node + `SourceSpan`, and an attempt's reliability is decided by
the question's recorded quality, not by the learner's ability.

## Decisions

### D1 — Assessment is its own bounded domain

`app/domain/assessment.py` owns the question vocabulary, the attempt model, and the deterministic
scoring. Nothing in `domain/quality.py` or `domain/canonical.py` changes. Questions are
document-scoped and owner-authored: the seed bank is curated code, and users extend the bank over
their own documents.

### D2 — Question schema (`question-v1`)

A question carries: `question_id` (server-minted), `document_id`, `tenant_id`, `owner_user_id`,
`version` (the canonical version its evidence spans were computed against), `kind`
(`multiple_choice | ordering | matching | short_answer`), `prompt`, `choices` (labels for
choice-like kinds), `answer_key` (kind-specific), `evidence` (`node_stable_id` + `SourceSpan` +
byte offsets validated against the original where available), `quality` (`draft | reviewed |
retired`), and `scoring_version`. Creating with `quality = reviewed` is an explicit curator act —
drafts are servable to their author for rehearsal but never count as reliable evidence.

### D3 — Deterministic scoring (`ASSESSMENT_SCORING_VERSION = "assessment-scoring-v1"`)

`score_attempt(question, answer)` is a pure function, unit-tested for reproducibility (same inputs
→ same result, always):

- `multiple_choice` — the submitted option label must equal the key exactly.
- `ordering` — the submitted sequence must equal the key sequence exactly; no partial credit in v1
  (partial credit is where false precision creeps in).
- `matching` — the submitted pair mapping must equal the key mapping exactly.
- `short_answer` — accepted only when the question carries an accepted-answer list; the submission
  is matched after Unicode casefold + whitespace collapse. A short-answer question **without**
  accepted answers is refused at attempt time (`UnsupportedScoring`) — never scored by vibes.

The result records `correct`, the `scoring_version`, and the question's `quality` **at score time**
so consumers can filter evidence by the rules that produced it.

### D4 — Attempts and appeals

An attempt is server-scored at submission (the client never reports correctness): `attempt_id`,
`question_id`, `document_id`, `tenant_id`, `user_id`, `answer`, `confidence` (0–100, optional raw
signal for F5-04), `correct`, `scoring_version`, `question_quality`, `status` (`scored |
appealed`), `created_at`. An appeal sets `status = appealed` with a bounded reason; appealed
attempts keep their original score (the score is evidence of what happened) but are excluded from
reliable aggregates — the exclusion is the point, and F5-04 will honor it. One appeal per attempt;
re-appeal is a client error.

### D5 — Serving questions honestly

`GET /questions?version=` returns only questions whose `quality = reviewed` **and** whose `version`
matches the requested canonical version. Drafts/retired/stale-version questions are not silently
mixed in: rehearsal access to drafts is a separate owner-only listing. This is the mechanical
enforcement of "low-quality questions do not silently count as reliable evidence".

### D6 — Persistence and API

Migration `0011_assessment.py`: `assessment_questions` and `assessment_attempts` (tenant-scoped;
attempts FK questions). Repository port in `application/ports.py`, in-memory mirror with the same
keys, SQL implementation. API under `/api/v1/documents/{document_id}/questions`:

- `POST` — create a question (curator act; `quality` is an explicit field).
- `GET ?version=` — servable reviewed questions (D5).
- `GET /drafts` — the owner's draft/retired questions (rehearsal).
- `POST /{question_id}/attempts` — submit an answer, get the deterministic score.
- `GET /attempts` — the owner's attempt history.
- `POST /attempts/{attempt_id}/appeal` — mark appealed with a reason.

Ownership follows the per-document rule (ADR 0011): only the document owner reads its questions and
writes its attempts; every denial is audited.

### D7 — Seed bank

`domain/assessment_seed.py` ships a small curated, `reviewed` question set over the canonical test
fixture (`tests/fixtures/canonical/example-rich.json`) as loadable data — the bank is not empty on
day one and the scoring rules have real material to be tested against.

## Consequences

- The deliverable "assessment UI" ships as the API contract; UI wiring follows, as in F5-01.
- No generative component exists anywhere in this package: the bank is curated, scoring is pure,
  and the only ML-adjacent field (`confidence`) is a stored raw signal.
- Ordering/matching partial credit and statistically validated difficulty are future work and must
  arrive as a new `scoring_version`, never as a silent change to v1 results.
