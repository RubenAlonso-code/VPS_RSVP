# F0-04 — Configure developer tooling and CI

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 0 — Foundation and engineering system
**Branch:** `feature/f0-04-tooling-and-ci`
**Status:** complete — F0-04 closed at commit `526f6bb`

## Goal

Make formatting, linting, typing, unit tests, contract tests, image and dependency scans, and secret
detection consistent — the same commands locally and in CI, with failures that name their cause.

## Specification (from the plan)

- **Objective:** Make formatting, linting, typing, unit tests, contract tests, image/dependency scans,
  and secret detection consistent.
- **Prerequisites:** F0-01, F0-03.
- **Steps:** Pin tools; configure Python and TypeScript checks; add deterministic test commands; cache
  dependencies safely; publish test artifacts without source document contents.
- **Deliverables:** CI workflows, pre-commit hooks where appropriate, `make lint`, `make typecheck`,
  `make test`.
- **Acceptance criteria:** CI runs from a clean checkout; failures are actionable; generated-code drift
  and accidental secrets are rejected.
- **Verification:** Intentionally introduce and then remove one lint, contract-drift, and fake-secret
  failure.
- **Risks/notes:** Keep local and CI commands equivalent. Do not make hooks mutate files after review
  candidate creation.

## Design decisions taken

1. **Secret scanning uses `gitleaks git`, not `gitleaks dir`.** The working tree legitimately contains a
   local `.env` with generated secrets, which is ignored by git and never committed. Scanning the
   filesystem would make the local gate fail permanently while CI passed, which is exactly the
   local/CI divergence the plan warns against. Scanning commits is also the risk that matters:
   content that was committed. Measured: the history scan finds 1 finding, the tree scan finds 8.
2. **One narrow allowlist entry, verified for precision.** The single history finding is a false
   positive: the placeholder `<garage-admin-token>` followed by `GARAGE_ZONE=dc1` matches the generic
   API-key rule. The allowlist is scoped to the `env.example` path **and** requires the match to
   contain an angle-bracket placeholder, so a real credential placed in that file would still be
   caught. That precision is verified, not assumed.
3. **Pre-commit hooks only check; none of them mutate files.** The plan's risk note forbids hooks that
   rewrite files after a review candidate is created. `ruff format` runs with `--check` and
   `ruff check` without `--fix`, deliberately.
4. **The image gate is CRITICAL and fixable only.** Measured: the images carry 5 HIGH findings in
   their Debian base with no available fix. Gating on those would make CI permanently red for a
   problem this repository cannot fix, and a permanently red gate is ignored. The gate therefore fails
   on CRITICAL vulnerabilities that have a fix, and the full report is still produced.
5. **Tool versions are pinned exactly** in `apps/api/requirements-dev.txt` and in the Node
   `devDependencies`, because the plan's first step is "pin tools". Ranges satisfied that requirement
   poorly.
6. **Everything runs through `make`.** CI calls the same targets a developer calls, so the two cannot
   drift. A CI job that ran its own command line would be a second source of truth.
7. **`make scan-images` needs Docker and a vulnerability-database download**, so it is excluded from
   `make ci` and runs as its own target and its own CI job.
8. **This repository has no git remote, so the workflow cannot execute here.** The acceptance
   criterion "CI runs from a clean checkout" is verified by cloning the committed branch into a fresh
   directory and running the same gate there. The workflow file is written and validated by
   construction — every step calls a `make` target that is exercised locally — but it is not claimed
   to have run.

## Files in scope

| Path | Purpose |
| --- | --- |
| `.github/workflows/ci.yml` | CI: lint, typecheck, test, contracts, secrets, audit, image scan |
| `.gitleaks.toml` | Secret-scanning configuration and the narrow allowlist |
| `.pre-commit-config.yaml` | Check-only hooks |
| `ruff.toml` | Python lint and format configuration |
| `mypy.ini` | Python typing configuration |
| `apps/web/eslint.config.mjs` | TypeScript lint configuration |
| `apps/api/requirements-dev.txt` | Exactly pinned development tooling |
| `apps/web/package.json` | Pinned ESLint devDependencies and a `lint` script |
| `Makefile` | `lint`, `format-check`, `typecheck`, `test`, `secrets`, `audit`, `scan-images`, `ci` |
| `docs/development/tooling.md` | What each check is, how to run it, and what a failure means |
| `docs/decisions/0008-quality-gates.md` | ADR for the gate policy and its limits |
| `apps/api/app/api/schemas.py` | Formatting changes if the formatter requires them |

## Out of scope

- Test fixtures, golden parser formats, adversarial taxonomy — **F0-05**
- Release, deployment, and rollout automation — **Phase 7**
- Publishable test artifacts: there is no artifact to publish yet, and the plan's constraint (never
  publish source document contents) is recorded as a rule for when there is.

## Tasks

- [x] F0-04-a — Pin tools; add ruff, mypy, and ESLint configuration.
- [x] F0-04-b — Secret scanning: configuration, narrow allowlist, and a precision test.
- [x] F0-04-c — Dependency and image scanning.
- [x] F0-04-d — Makefile targets and the umbrella `make ci`.
- [x] F0-04-e — CI workflow.
- [x] F0-04-f — Check-only pre-commit hooks.
- [x] F0-04-g — Tooling documentation and ADR 0008.
- [x] V-1 — Local gate and three deliberate failures.
- [x] V-2 — Clean-clone run against the committed state: every gate, including the Docker-dependent ones.
- [x] C-1 — Work-unit commit: `526f6bb` (21 files, 5590 insertions).

## Evidence

Recorded 2026-10-08, branch `feature/f0-04-tooling-and-ci`.

### The gate, executed

| Gate | Result |
| --- | --- |
| `make lint` | exit 0 — `ruff check` clean, 41 files already formatted, `eslint --max-warnings=0` clean |
| `make typecheck` | exit 0 — `mypy` clean over 14 source files, `tsc --noEmit` clean |
| `make test` | exit 0 — 16 comparator tests, 13 API tests |
| `make secrets` | exit 0 — `no leaks found` across 6 commits |
| `make audit` | exit 0 — both `pip-audit` runs clean, production `npm audit` clean, dev-only advisories reported and not gated |
| `make ci` | **exit 0 in 27 s**, ending with `All quality gates passed.` |
| `make scan-images` | exit 0 — `rsvp-api` (debian 13.7) and `rsvp-web` (alpine 3.24.2) have no CRITICAL fixable vulnerability |

### The three deliberate failures (V-1)

| Deliberate failure | Result |
| --- | --- |
| Unused import in `apps/api/app/api/health.py` | `make lint` exit 2, naming `F401 [*] json imported but unused` with the exact line. Reverted; lint green again. |
| Tampered summary in `packages/contracts/openapi.json` | `make contracts-check` non-zero, `FAIL: ... has drifted from the application`. Reverted; check green again. |
| A fake credential committed into `env.example` | Performed in a throwaway clone, because committing a secret here would mark this history permanently. Detected: `leaks found: 1`, exit 1. This repository re-checked afterwards: `no leaks found`. |

### Nine things found and resolved

1. **`pytest` 8.4.2 carried `PYSEC-2026-1845`.** Upgraded to 9.1.1 rather than exempted. The suite still passes on pytest 9.
2. **`postcss` 8.4.31, pulled in by Next, carried four advisories**, three of them high. Fixed with a `postcss: ^8.5.29` override rather than accepted. Verified: Next now resolves to postcss 8.5.29 and `npm audit --omit=dev` reports **0 vulnerabilities**.
3. **`next` 15.5.27 still carries a moderate advisory whose only fix is a major upgrade to Next 16.** That is a product decision, not a tooling one. It is left visible in the ungated report and recorded as a residual in ADR 0008 rather than hidden by widening the gate.
4. **The base images carry 5 HIGH advisories with no available fix** (Debian `perl-base`, `util-linux`). Gating on those would make CI permanently red for something this repository cannot fix, so the gate is CRITICAL and fixable only. The full report remains available.
5. **The dev-only lint chain carries 5 high advisories with no upstream fix.** Gated production dependencies are clean; the full tree is audited and printed in the same target, so the finding stays visible. This is a scoping decision that hides real findings from the pass/fail signal, and is recorded as such.
6. **`gitleaks dir` over-suppresses while `gitleaks git` is precise.** With the allowlist in place, directory mode merged the false positive and a real credential into a single multi-line match and allowlisted both; history mode suppressed only the false positive. **This invalidated the first precision test**, which had used directory mode. `make secrets` therefore uses history mode only, and the difference is documented in `docs/development/tooling.md`.
7. **The allowlist path pattern was mode-dependent.** `^env\.example$` matched in history mode (repository-relative paths) and not in directory mode (prefixed paths). The pattern is now anchored at a path boundary, which works in both.
8. **The `env.example` false positive was fixed at its source, and the allowlist covers only the revision that cannot be changed.** History cannot be reordered, so an allowlist entry is unavoidable for the already-committed revision; the template was reordered so the pattern cannot recur. Precision is **measured, not asserted**: 0 findings on this repository, 1 on a clone with a credential committed into that file, and 2 in the same clone with no allowlist at all.
9. **Two sequencing errors of my own.** Twice in this package I issued a file edit and the command that consumes it in the same tool batch, so the command ran against the previous version of the file and the result looked like a failure of the change. Both times the change was fine. Recorded because it affected the evidence I reported, not only my efficiency.

### On the CI workflow

The workflow at `.github/workflows/ci.yml` has **never executed**: this repository has no git remote. Every job calls a `make` target that is exercised locally, so the workflow is validated by construction. The acceptance criterion "CI runs from a clean checkout" is verified separately, by cloning the committed branch into a fresh directory and running the gate there; that result is recorded in a follow-up note because a clone only contains committed content.

### Deliverable notes

- Pinned: `ruff` 0.16.10, `mypy` 2.4.0, `pytest` 9.1.1, `httpx` 0.28.1, `pip-audit` 2.10.1, `pre-commit` 4.6.2, `eslint` 9.39.5, `eslint-config-next` 15.5.27, and the scanner images `gitleaks:v8.30.1` and `trivy:0.75.0`.
- `ruff` uses `line-length = 120`, not the tool default of 88: the existing source is written at that width and reformatting to 88 would have produced a large mechanical diff for no gain.
- Formatting normalisation touched only 3 files, in 10 insertions and 14 deletions.
- Known limitation, stated rather than implied: transitive Python dependencies are still resolved at install time. A full lock file is a follow-up.

### The acceptance criterion: the gate on a clean checkout (V-2)

A clone only contains committed content, so this had to run after the commit. Cloned
`526f6bb` into a fresh directory and ran the gate there:

| Step | Result |
| --- | --- |
| `git clone` | 105 tracked files, commit `526f6bb` |
| Is there a `.env` in the clone? | **No.** Only `env.example`. Secrets are not committed. |
| `make help` (the default goal) | lists every target |
| `make tools` | exit 0 — installed the pinned tooling from scratch |
| `make lint` | exit 0 |
| `make typecheck` | exit 0 |
| `make test` | exit 0 — 16 comparator tests, 13 API tests |
| `make secrets` | exit 0 — `no leaks found` |
| `make audit` | exit 0 |
| `make bootstrap` | exit 0 — generated a local `.env` |
| `make build` | exit 0 |
| `make contracts-check` | exit 0 |

This is the closest available substitute for "CI runs from a clean checkout", given that the
repository has no remote. Every job in the workflow reduces to one of these steps.

### Work-unit commit

| Field | Value |
| --- | --- |
| Hash | `526f6bb444604f39576cc2b50c6e414ce86c824a` |
| Short | `526f6bb` |
| Branch | `feature/f0-04-tooling-and-ci`, branched from `main` before the first write |
| Author | `RSVP Maintainers <maintainers@rsvp.invalid>` (repository-local placeholder identity) |
| Subject | `feat(tooling): add quality gates, secret scanning, and CI` |
| Diff | 21 files changed, 5590 insertions(+), 220 deletions(-) |
| Working tree after commit | clean |

### Post-closure addendum

The evidence above records that the CI workflow had never executed, and named that as the one limitation
of this package. **That limitation is now closed.**

The repository was published to a private remote, and the first CI execution ran against commit
`890b767` with all jobs green. The acceptance criterion "CI runs from a clean checkout" is therefore
platform-verified rather than hand-verified, which was the only criterion of F0-04 that depended on
running outside this machine.

This addendum is appended rather than integrated because the text above is the record of what was true
when the package closed. Rewriting it would destroy the evidence that the limitation was known and
named, which is part of what the verification was for.

One lesson is worth keeping: the same claim, "the workflow has not run yet", was written into the
repository twice and became false twice within the hour — first when the remote appeared, then when the
workflow executed. The durable fix was to stop asserting volatile state in a committed file and point at
the Actions tab instead.

## Blockers and notes

- Delegation to `gentle-ai-worker` remains unavailable from this session: the runtime rejects the
  bootstrap because the session root is not a repository. Implementation is executed inline and
  reported as a delegation fallback.
- Disk is at 68% (16 GB free). The Trivy vulnerability database and its image add roughly 300 MB.
