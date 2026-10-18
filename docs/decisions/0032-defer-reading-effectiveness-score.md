# ADR 0032: Defer the Reading Effectiveness Score (F5-05)

- Status: accepted (product decision: defer)
- Date: 2026-10-18
- Package: F5-05 — Define optional Reading Effectiveness Score
- Decided by: product owner (explicit gate, this session)

## Context

The plan (F5-05) makes the Reading Effectiveness Score (RES) conditional on an explicit product
decision: a composite score is only justified if product stakeholders still need one, and the plan
itself names deferral as the sensible default until pilot evidence supports its usefulness.
Package F5-04 (ADR 0031) already delivers versioned, raw, sample-honest measures — the outcomes
RES would have summarized.

## Decision

- **D1 — RES is deferred.** No RES calculation, endpoint, or UI exists after this package. The
  product ships raw measures only (ADR 0031): speed, comprehension, retention, effort, pauses,
  rewinds, and sample quality, each versioned and caveated.
- **D2 — Raw measures stay the product's only reported outcomes.** No composite number competes
  with them; nothing implies validated learning outcomes or causality.
- **D3 — Re-evaluation conditions.** RES may be revisited only when all of these hold:
  (a) a named product stakeholder requests it with the decision it would support;
  (b) pilot evidence shows the raw measures are insufficient for that decision;
  (c) a written spec covers normalization population, missing data, uncertainty, fatigue
  treatment, versioning, explanation, and opt-out.
- **D4 — Constraints if later approved.** The score would be product-defined and labeled as such,
  versioned, subordinate to the raw measures shown beside it, fully inspectable component by
  component, opt-out, and free of medical or scientific claims.

## Consequences

- This package's deliverable is this decision record; the plan's conditional implementation is
  intentionally not built.
- The insights layer (F5-04) needs no changes: nothing consumes or reserves a composite slot.
- Revisiting this decision requires a new ADR that supersedes this one and satisfies D3.
