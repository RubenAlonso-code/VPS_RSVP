# Tooling and quality gates

What each gate is, how to run it, and what a failure means. Every gate is a `make` target, and CI calls
those same targets, so a command that works locally works in CI by construction.

Source of the requirement: `docs/architecture/PLAN_RSVP.md`, F0-04. The gate policy and its limits are
recorded in [ADR 0008](../decisions/0008-quality-gates.md).

## The gate

```bash
make ci     # everything below, in order
```

Individually:

| Target | Checks | A failure means |
| --- | --- | --- |
| `make lint` | `ruff check`, `ruff format --check`, `eslint --max-warnings=0` | Formatting or lint diverged. Run `make format` for Python, `npm --prefix apps/web run lint` for TypeScript. |
| `make typecheck` | `mypy` over `apps/api/app`, `tsc --noEmit` over the web app | A type changed incompatibly, or the generated contract no longer matches the hand-written client. |
| `make test` | Contract-compatibility tests, API tests | Behaviour changed. The report names the failing case. |
| `make contracts-check` | Golden drift, then breaking-change classification | Either the API changed without regenerating the contract, or a breaking change was not versioned. |
| `make secrets` | `gitleaks` over git history | A credential was committed. |
| `make audit` | `pip-audit`, `npm audit` | A production dependency has a high or critical advisory. |
| `make scan-images` | `trivy` over the built images | An image has a *fixable* critical vulnerability. |

`make scan-images` is not part of `make ci`: it needs the images to be built and downloads a
vulnerability database, so it runs as its own job.

## Installation is automatic

`make lint`, `make typecheck`, and `make test` depend on file targets for the virtualenv and the two
`node_modules` directories. `make` creates them when they are missing and refreshes them when a
requirements file or a lockfile changes. No target tells you to install something first.

`make tools` does the same thing explicitly.

## Pinned tools

Tool versions are exact, in `apps/api/requirements-dev.txt` and in the Node `devDependencies`. Scanner
images are pinned by version too (`gitleaks:v8.30.1`, `trivy:0.75.0`), so a scan result is reproducible
and a behaviour change in a scanner is a deliberate upgrade.

**Known limitation:** transitive Python dependencies are still resolved at install time. A full lock
file is a follow-up, not something this repository already has.

## Formatting is applied, never checked-and-fixed

`make lint` verifies formatting and never rewrites a file. `make format` rewrites files and is meant to
be run **before** a review candidate exists. The pre-commit hooks are check-only for the same reason:
a hook that rewrites a file after a candidate was created would make the reviewed artifact differ from
what the reviewer approved.

## Secret scanning scans history, not the working tree

`gitleaks git` scans committed content. The working tree is deliberately not scanned, because a local
`.env` holds real generated secrets, is ignored by git, and has never been committed; scanning it would
make the local gate fail permanently while CI passed.

**`gitleaks dir` behaves differently and can over-suppress.** Measured: with the allowlist in
`.gitleaks.toml`, directory mode merged a false positive and a real credential into one multi-line match
and allowlisted both. History mode correctly suppressed only the false positive. Use `make secrets`,
which uses history mode.

## The one allowlist entry

`.gitleaks.toml` contains exactly one allowlist entry, and it exists because history cannot be edited.
An already-committed revision of `env.example` had the placeholder `<garage-admin-token>` followed by
`GARAGE_ZONE=dc1`, which the generic API-key rule read as a key and a credential. The template was
reordered so the pattern cannot recur; the allowlist covers the revision that is already in history.

It requires **both** that path **and** the literal placeholder text to match. Verified by measurement,
in history mode:

| Scenario | Findings |
| --- | --- |
| The repository as it stands | 0 |
| A clone with a real credential committed into `env.example` | 1, and it is the credential |
| The same clone with no allowlist at all | 2 |

## Test artifacts

CI publishes one artifact: the test log. It contains test output and never source document contents.
When document fixtures arrive (F0-05 and Phase 1), any new artifact must be scrubbed of extracted text
before it is uploaded. The plan states this as a constraint, and this note is where it becomes an
instruction.

## Adding a gate

Add a `make` target, add it to `ci`, and call the target from the workflow. Do not add a command line
to the workflow that is not also a target.
