# F0-05 — Establish test fixtures and quality conventions

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 0 — Foundation and engineering system
**Branch:** `feature/f0-05-test-fixtures`
**Status:** complete — F0-05 closed at commit `9e685a3`, and Phase 0 closed with it

## Goal

Provide safe fixtures and a consistent test vocabulary before parsers and readers are built, so that
Phase 1B has something trustworthy to parse and a defined way to compare results.

## Specification (from the plan)

- **Objective:** Provide safe fixtures and a consistent test vocabulary before parsers and readers are built.
- **Steps:** Create fixture manifests, provenance fields, canonical golden format, adversarial taxonomy,
  builders, and review rules for golden updates.
- **Deliverables:** Fixture package, sample TXT/Markdown/HTML, fixture manifest schema, golden-review guide.
- **Acceptance criteria:** Every fixture has provenance and expected policy outcome; no real/private data is present.
- **Verification:** Fixture inventory test; license/provenance field validation; secret and PII scans.
- **Risks/notes:** Binary fixtures can bloat history; keep them minimal and document any external generation recipe.

## Design decisions taken

1. **The manifest is JSON, not YAML.** It is read by a validator that must run with the standard library
   only, consistent with the checks established in F0-01. Adding a YAML dependency to read the fixtures
   would make the fixture layer depend on the thing it is meant to test.
2. **The JSON Schema is fully enforced, or it is not shipped.** A hand-written validator supporting a
   declared keyword subset validates every fixture entry. The validator **fails on any schema keyword it
   does not implement**, so the schema can never contain a rule that is silently unenforced. A schema
   that looks enforced but is not would be worse than no schema.
3. **Adversarial classes that require binaries are documented, not committed.** The plan's risk note is
   explicit: binary fixtures bloat history. Each such class carries an external generation recipe and is
   marked uncommitted, and the tests require that every uncommitted class has a recipe.
4. **Every fixture declares its expected policy outcome** — accepted, accepted after sanitization, or
   rejected — because "here is a hostile file" without saying what should happen to it is not a test.
5. **The golden format is defined and machine-verified before any parser exists.** The example golden is
   built by the package's own builders, and the test asserts it can be rebuilt byte for byte. That gives
   Phase 1B a defined target and gives the format the same drift discipline as the API contract.
6. **The format is checked for traceability, not just shape.** Every token must map to a source span
   whose slice in the fixture equals the token text. Source traceability is a Phase 1B acceptance
   criterion, so the format makes it checkable from the start.
7. **PII and secret scanners are heuristic, and their limits are stated.** The tests prove the scanners
   can fail, by planting a sample, and document what they cannot see.
8. **All fixture content is authored here.** Synthetic, licence `CC0-1.0`, no external source, which
   removes the licensing question instead of documenting it.

## Files in scope

| Path | Purpose |
| --- | --- |
| `packages/test-fixtures/manifest.json` | The inventory: every fixture with provenance and expected outcome |
| `packages/test-fixtures/taxonomy.json` | Adversarial classes, with recipes for the uncommitted ones |
| `packages/test-fixtures/schema/manifest.schema.json` | The published manifest shape |
| `packages/test-fixtures/schema/taxonomy.schema.json` | The published taxonomy shape |
| `packages/test-fixtures/fixtures/**` | Sample TXT, Markdown, and HTML, including hostile cases |
| `packages/test-fixtures/golden/FORMAT.md` | Canonical golden format |
| `packages/test-fixtures/golden/example-minimal.json` | A golden document for one fixture |
| `packages/test-fixtures/builders.py` | Reference builders for golden documents |
| `packages/test-fixtures/validators.py` | Schema subset validator, PII scanner, secret scanner |
| `packages/test-fixtures/tests/test_fixtures.py` | Inventory, provenance, scans, scanner self-tests |
| `packages/test-fixtures/README.md` | Package guide, including how to add a fixture |
| `docs/development/golden-review.md` | Golden-review guide |
| `docs/decisions/0009-fixture-policy.md` | ADR for the fixture policy |
| `Makefile` | `make test` also runs the fixture tests |

## Out of scope

- Parsers, extraction, and real golden outputs — **Phase 1B**
- OCR and hostile PDF/EPUB/DOCX fixtures — **Phase 2**
- Upload limits enforcement in code — **Phase 1A**, which consumes the declaration, not the file

## Tasks

- [x] F0-05-a — Package skeleton, fixture set, manifest and taxonomy schemas.
- [x] F0-05-b — Sample TXT, Markdown, and HTML fixtures, including hostile cases.
- [x] F0-05-c — Canonical golden format, example golden, and builders.
- [x] F0-05-d — Validators: schema subset, PII scan, secret scan.
- [x] F0-05-e — Fixture tests: inventory, provenance, scans, and self-tests.
- [x] F0-05-f — Golden-review guide, package README, ADR 0009, Makefile and tree-check wiring.
- [x] V-1 — Gate and three isolated deliberate failures.
- [x] C-1 — Work-unit commit: `9e685a3` (41 files, 2787 insertions).

## Evidence

Recorded 2026-10-08, branch `feature/f0-05-test-fixtures`.

### What the package contains

| Item | Count |
| --- | --- |
| Fixtures | 18 (11 text, 3 Markdown, 4 HTML) |
| Adversarial classes | 20 — 14 committed with fixtures, 6 uncommitted with a documented recipe |
| Fixture tests | 47 |
| Expected outcomes | 6 accepted, 8 accepted after sanitization, 4 rejected |

### Verification (V-1) — all green

| Check | Result |
| --- | --- |
| `make test` | 16 comparator + **47 fixture** + 13 API tests |
| `make ci` | exit 0 in 28 s, ending with `All quality gates passed.` |
| Fixture provenance and inventory | every fixture has provenance, an expected outcome, a matching digest, and no undeclared file exists in the tree |
| PII and secret scans over every fixture | no findings |
| Domains referenced by fixtures | all end in `.invalid`, asserted |
| Golden format invariants | token indices contiguous, node references resolve, every span slices back to its own text, nodes ordered and non-overlapping |
| Byte-exact fixtures | regenerated from their committed recipe and compared byte for byte |
| `git check-attr text` on a byte-sensitive fixture | `text: unset`, so git will not normalise it on checkout |

### The three deliberate failures, each isolated to the check that must catch it

| Deliberate failure | Result |
| --- | --- |
| Removed `provenance` from a manifest entry | `$.fixtures[0]: missing required property 'provenance'` |
| Planted `a.person@example.com` in a fixture, then regenerated the manifest so only the scan could fail | `[('email', 'a.person@example.com')]` |
| Replaced a manifest digest with zeros | drift assertion failed |

Each was reverted, and the suite returned to 47 passing tests.

### Six things found and resolved

1. **The F0-01 checks were never wired into the gate.** Found while reviewing the Phase 0 exit criteria as a
   set: `make ci` did not run the repository-tree, dependency-boundary, or documentation-link checks. The
   Phase 0 criterion "boundary tests prevent framework leakage into domain code" was therefore satisfied
   by three scripts that no gate called. Fixed by adding a `make checks` target, including it in `make ci`,
   and calling it from the CI workflow. **This is the most consequential finding of the package**, and it
   was found by reading the exit criteria rather than the code.
2. **`mypy` could not see class attributes assigned in `setUpClass`**, producing 20 errors. Fixed with
   class-level annotations, which is also clearer to a reader.
3. **`.gitattributes` was required, not optional.** A CRLF, BOM, NUL, or invalid-UTF-8 fixture is only
   meaningful if git hands back the same bytes; without `-text`, whether a fixture survives a clone would
   depend on each client's `core.autocrlf`. A test asserts the attribute through `git check-attr`.
4. **The manifest generator caught a fixture that did not exist yet.** `empty.txt` was declared in the
   manifest before it was created, and the generator failed loudly with `FileNotFoundError` rather than
   writing a manifest with a digest computed from nothing.
5. **`ruff` and formatting needed normalisation** on the new package: a nested `if` flagged as `SIM102`,
   and one over-long line. Applied with `make format` before the review candidate existed, as the tooling
   policy requires.
6. **Third occurrence of my own sequencing error**: an edit and the command consuming it in the same tool
   batch, so the command read the previous version and the result looked like a failure of the change. It
   happened again with `empty.txt` in this package. The lesson is now recorded in three packages.

### Phase 0 exit criteria, verified as a set

F0-05 is the last package of Phase 0, so the phase's own criteria become checkable:

| Criterion | Evidence |
| --- | --- |
| Clean bootstrap and health check are reproducible | `make bootstrap` and `make health` exit 0; 8/8 services healthy, both entrypoint probes answer |
| Contract generation and compatibility checks pass | `make contracts-check` exits 0 |
| Boundary tests prevent framework leakage into domain code | `make checks` exits 0, and exits non-zero naming `file:line` when a forbidden import is introduced |
| CI rejects lint, type, test, secret, and dependency-policy failures | `make ci` chains `checks lint typecheck test contracts-check secrets audit`; the deliberate failures for lint, drift, secrets, provenance, and PII were each observed failing |

The fourth criterion is met by construction plus observed failure: the workflow has still never executed,
because the repository has no remote.

### Work-unit commit

| Field | Value |
| --- | --- |
| Hash | `9e685a3bc03ce27442ebbc93e25c02077786ef4a` |
| Short | `9e685a3` |
| Branch | `feature/f0-05-test-fixtures`, branched from `main` before the first write |
| Author | `RSVP Maintainers <maintainers@rsvp.invalid>` (repository-local placeholder identity) |
| Subject | `feat(fixtures): add safe fixtures, adversarial taxonomy, and golden format` |
| Diff | 41 files changed, 2787 insertions(+), 16 deletions(-) |
| Working tree after commit | clean |

## Blockers and notes

- Delegation to `gentle-ai-worker` remains unavailable from this session: the runtime rejects the
  bootstrap because the session root is not a repository. Implementation is executed inline and reported
  as a delegation fallback.
- F0-05 is the last package of Phase 0. Closing it makes the Phase 0 exit criteria checkable as a set:
  reproducible bootstrap, contract checks, boundary tests, and CI rejecting lint, type, test, secret,
  and dependency-policy failures.
