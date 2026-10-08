# 0003. Canonical content model with immutable versions

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

Reading material arrives in heterogeneous formats, and the platform must measure comprehension,
retention, and progress in a way that is comparable across documents. Progress, annotations, and
assessments must also survive a change of device, layout, or document version.

## Decision

Represent every ingested document as a **canonical content model** of content nodes and content
tokens, produced by the ingestion pipeline, and keep **immutable content/version records separate from
mutable user activity**.

From `docs/architecture/README.md:552`:

> The relational model keeps immutable content/version records separate from mutable user activity.

Reader position is stored against canonical content tokens rather than pixels, so switching devices or
layouts does not lose progress (`docs/architecture/README.md:78`).

A replacement upload creates a new immutable document version and a mapping attempt between the old and
new content nodes (`docs/architecture/README.md:283`), and the API exposes canonical content by range
(`docs/architecture/README.md:612`).

## Consequences

- Source formats do not leak into readers; only canonical content does.
- Progress and annotations survive device and layout changes, and document changes are explicit
  version transitions rather than silent overwrites.
- Ingestion must be idempotent and traceable back to the source. Token round-trip is an explicit
  acceptance criterion of the canonical-ingestion package.
- Storage grows with every version, so a retention and deletion policy is required rather than optional.
- Mapping between document versions is best-effort by nature and must be represented as such, not as a
  guarantee.

## Sources

- `docs/architecture/README.md:78` — position is stored against canonical content tokens, not pixels.
- `docs/architecture/README.md:189` — the store step keeps the immutable original.
- `docs/architecture/README.md:283` — a replacement upload creates a new immutable document version plus a mapping attempt.
- `docs/architecture/README.md:552` — immutable content/version records are kept separate from mutable user activity.
- `docs/architecture/README.md:612` — the API reads canonical content by range.
