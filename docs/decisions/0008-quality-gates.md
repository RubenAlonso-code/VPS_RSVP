# 0008. Quality gate policy, and what it deliberately does not gate

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

Package F0-04 requires formatting, linting, typing, tests, contract checks, scans, and secret detection
to be consistent, with failures that are actionable. It does not say what should be gated, and the
answer is not obvious: this repository's images sit on a Debian base with vulnerabilities nobody here
can fix, and its test tooling depends on packages that are themselves advisories.

A gate that fails for reasons the repository cannot fix is a gate that gets ignored, and then it stops
protecting anything. Each decision below is therefore about where the line goes, and the line is stated
rather than implied.

## Decision

**Every gate is a `make` target, and CI calls those targets.** A job with its own command line would be
a second source of truth and the two would drift. `make ci` is the whole gate locally.

**Tools are pinned exactly**, including scanner images by version. A scan whose scanner version is
unknown is not reproducible.

**The image gate covers CRITICAL findings that have a fix.** Measured on this repository's images: with
HIGH included, the scan reports 5 findings in the Debian base with no available fix. Gating on those
would make CI permanently red for something outside this repository's control. The full report is still
producible; only the gate is narrowed.

**The dependency gate covers production dependencies at high and critical severity.** The full tree is
still audited and printed, but dev-only advisories do not fail the build, because at the time of writing
the lint tooling chain carries high-severity advisories with no upstream fix. This is a scoping
decision that hides real findings from the pass/fail signal, so the full audit runs in the same target
and stays visible.

**Secret scanning scans git history, not the working tree.** A local `.env` holds real generated
secrets, is ignored by git, and has never been committed. Scanning the filesystem would make the local
gate fail permanently while CI passed.

**Exactly one allowlist entry exists**, because history cannot be edited: a false positive on the
placeholder `<garage-admin-token>` in an already-committed revision of `env.example`. The template was
reordered so the pattern cannot recur, and the entry requires both that path and the literal placeholder
text, so a real credential in the same file is still detected. That precision is measured, not assumed:
0 findings on the repository, 1 on a clone with a credential committed into that file, 2 with no
allowlist at all.

**No gate mutates a file.** `make lint` verifies and never rewrites. Formatting is applied by
`make format`, deliberately, before a review candidate exists. The pre-commit hooks are check-only. The
plan's risk note forbids hooks that rewrite files after a candidate is created, because the reviewed
artifact would stop matching what the reviewer approved.

**Narrow suppression is always a last resort after fixing the cause.** The `postcss` finding was fixed
by an override rather than accepted. The `env.example` false positive was fixed at its source, and the
allowlist covers only the revision that cannot be changed.

## Consequences

- The gate is trustworthy because everything in it can be fixed by someone in this repository.
- Two real findings from the first run are fixed rather than suppressed: `pytest` 8.4.2 (`PYSEC-2026-1845`)
  was upgraded to 9.1.1, and `postcss` 8.4.31 pulled in by Next was overridden to 8.5.29, removing four
  high-severity advisories from the production dependency tree.
- **A residual advisory remains and is not gated:** `next@15.5.27` carries a moderate advisory whose
  only fix is a major upgrade to Next 16. That upgrade is a product decision, not a tooling one, and is
  left visible rather than hidden.
- Dev-only advisories in the lint tooling chain remain reported and ungated. A reader who trusts only
  the exit code will not see them; a reader who looks at the output will.
- The `next` upgrade and a full Python lock file are the two known follow-ups this policy defers.

## Sources

- `docs/architecture/PLAN_RSVP.md:194-207` — F0-04 objective, steps, deliverables, acceptance criteria, and risk notes.
- `docs/development/tooling.md` — the operational description of each gate.
- Measurements recorded in `odd/tasks/f0-04-tooling-and-ci.md`.
