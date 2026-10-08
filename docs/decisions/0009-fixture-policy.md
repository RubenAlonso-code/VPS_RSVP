# 0009. Fixture policy: synthetic, traceable, and enforced by a validator that cannot be decorative

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

Package F0-05 asks for safe fixtures and a consistent test vocabulary before parsers exist, and its
acceptance criterion is that every fixture has provenance and an expected policy outcome and that no real
or private data is present. It also warns that binary fixtures bloat history.

Three questions had to be answered that the plan does not answer:

1. What makes "no real or private data" a checkable statement rather than a promise?
2. How can the schema be trusted, given that validating against JSON Schema properly needs a dependency
   this repository does not have?
3. What happens to adversarial classes that cannot be stored as text?

## Decision

**All fixture content is authored in this repository and licensed `CC0-1.0`.** No external source, so the
licensing question is removed rather than answered.

**Hostile fixtures reference only reserved `.invalid` domains**, so nothing in the tree can reach a real
host even if a component follows its links.

**The "no private data" claim is enforced three ways**, because a claim in a manifest is not evidence:
the schema accepts only `contains_private_data: false`, a PII scanner runs over every fixture, and a
secret scanner runs over every fixture. Both scanners have tests proving they can fail.

**The JSON Schema is fully enforced or it is not shipped.** A hand-written validator supports a declared
keyword subset and **fails on any keyword it does not implement**. The alternative — a validator that
ignores unknown keywords — would let the schema state rules nobody applies, which is worse than having no
schema because it would be believed.

**Adversarial classes needing binaries are documented with a recipe, not committed.** The tests require
that every uncommitted class has a recipe and that no fixture references an uncommitted class, so the
coverage claim stays checkable without the bytes.

**The manifest and the golden example are generated, and their generators are committed.** Digests cannot
be maintained by hand, and a hand-maintained digest is wrong the first time somebody edits a fixture in a
hurry.

**Fixtures are protected from git normalisation.** `.gitattributes` marks the tree `-text`. Without it, a
CRLF or BOM fixture would depend on each client's `core.autocrlf`, which means the same commit could test
different bytes on different machines.

## Consequences

- Adding a fixture is a reviewed change with a declared purpose, taxonomy, provenance, and expected
  policy outcome. That is friction, and it is the intended friction: an undocumented hostile file is an
  observation, not a test.
- The validator's keyword restriction is a real constraint on future schemas. Someone who wants `oneOf`
  or `format` must extend the validator, and the failure message says so.
- The PII scanners have a large blind spot: names, addresses, and personal data inside ordinary prose.
  This is stated in the package README and in the scanners, rather than left for a reader to discover.
  The declared `contains_private_data` field exists partly because the scanners cannot cover it.
- The golden format is defined, specified, and machine-verified before any parser exists, so Phase 1B has
  a target rather than an improvisation. The example golden is built by `builders.py`, whose naive
  tokeniser is explicitly not the production tokeniser.
- Six adversarial classes carry recipes instead of files. A future contributor running them locally is
  exercising the pipeline; nothing in CI exercises those paths yet, and that remains true until Phase 2.

## Sources

- `docs/architecture/PLAN_RSVP.md:209-220` — F0-05 objective, steps, deliverables, acceptance criteria, verification, and the risk note on binary fixtures.
- `docs/architecture/README.md` — untrusted-input threat model, sanitization, and the DRM refusal policy.
- `packages/test-fixtures/golden/FORMAT.md` — the canonical golden format and its invariants.
- `docs/development/golden-review.md` — how a golden update is reviewed.
