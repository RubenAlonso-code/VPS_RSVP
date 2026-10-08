# F0-01 — Bootstrap repository and module boundaries

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 0 — Foundation and engineering system
**Status:** complete — F0-01 closed at commit `d868ee1`
**Branch:** none — repository has no commits yet (initial commit pending explicit authorization)

## Goal

Create the monorepo skeleton described in `docs/architecture/README.md` (Repository Structure)
without prematurely splitting deployable services, and establish the dependency rules that keep
framework and infrastructure code out of the domain layer.

## Specification (from the plan)

Steps mandated by the plan:

1. Create `apps/web`, `apps/api`, `packages/contracts`, `packages/rsvp-engine`,
   `packages/design-system`, `packages/test-fixtures`, `services`, `infra`, `docs`, `scripts`.
2. Define dependency rules: domain → ports; adapters → domain/application; transports → application.
3. Add architecture decision records for modular monolith, Celery, canonical content, and local playback.
4. Add ownership metadata and contributor commands.

## Deliverables

- Repository skeleton matching the documented tree.
- Dependency rules document.
- Initial architecture decision records (4).
- Contribution entrypoint.

## Acceptance criteria

- A clean checkout exposes one documented path to install, run, test, and validate boundaries.
- Domain packages do not import HTTP, ORM, Celery, or provider SDKs.

## Verification

- Repository-tree check.
- Dependency-boundary test.
- Documentation link check.

## Design decisions taken for this VPS / repository

These are recorded because the plan states requirements without fixing the implementation mechanism.

1. **Verification scripts are dependency-free.** The three required checks are implemented under
   `scripts/` using only the Python standard library, so they run before any toolchain exists
   (packaging and CI belong to F0-04). F0-04 will wire them into `make` and CI.
2. **Original documents move into the documented `docs/` tree.** The plan's tree places
   architecture material under `docs/architecture/`, so `README.md` and `PLAN_RSVP.md` move there
   and the root `README.md` becomes the contributor entrypoint required by F0-01.
3. **The repository-tree check validates required paths rather than an exact tree.** The documented
   tree is the seed; every later package adds files. An exact-match check would fail on the first
   legitimate new file.
4. **No deployable service is split yet.** `services/` is created but empty; the plan marks
   `model-gateway` and `ocr` as optional and they arrive in Phases 2 and 5.
5. **Empty directories carry `.gitkeep`.** Git does not track empty directories, so the skeleton
   would otherwise not survive a clone.
6. **No `Makefile` yet.** The documented tree lists one at the repository root, but its targets are
   delivered by F0-02 (`bootstrap`, `up`, `down`, `health`) and F0-04 (`lint`, `typecheck`, `test`).
   Creating an empty one would be dead documentation, so the commands are documented in
   `CONTRIBUTING.md` and marked as not yet implemented instead.

## Files in scope

| Path | Purpose |
| --- | --- |
| `.gitignore` | Ignore local config, build output, caches, volumes |
| `README.md` | Contributor entrypoint (root, replaces moved architecture doc) |
| `CONTRIBUTING.md` | Contribution flow and required commands |
| `CODEOWNERS` | Ownership metadata |
| `docs/architecture/README.md` | Moved from repository root, unmodified |
| `docs/architecture/PLAN_RSVP.md` | Moved from repository root, unmodified |
| `docs/architecture/dependency-rules.md` | Dependency rule definitions |
| `docs/decisions/0001..0004-*.md` | Four architecture decision records |
| `docs/development/verification.md` | How to run the three checks |
| `scripts/check_repository_tree.py` | Repository-tree check |
| `scripts/check_dependency_boundaries.py` | Dependency-boundary test |
| `scripts/check_doc_links.py` | Documentation link check |
| `apps/`, `packages/`, `services/`, `infra/` | Skeleton directories per the documented tree |

## Out of scope

Deliberately excluded because they belong to later packages in the same phase:

- `compose.yaml`, container build files, health checks, `.env.example` — **F0-02**
- Contract package, OpenAPI generation, compatibility checks — **F0-03**
- Linting, typing, CI workflows, secret scanning — **F0-04**
- Test fixtures, golden format, adversarial taxonomy — **F0-05**

## Tasks

- [x] E0-1 — Initialize the Git repository and ignore file.
- [x] E0-2 — Move the two source documents into `docs/architecture/`.
- [x] F0-01-a — Create the monorepo directory skeleton.
- [x] F0-01-b — Write the dependency rules document.
- [x] F0-01-c — Write the four architecture decision records.
- [x] F0-01-d — Add ownership metadata and the contribution entrypoint.
- [x] F0-01-e — Implement the three verification checks.
- [x] V-1 — Execute all three checks and record evidence.
- [x] C-1 — Initial work-unit commit: `d868ee1` (root commit on `main`, 41 files, 2928 insertions).

## Evidence

Recorded 2026-10-08, on branch `main` with no commits yet.

### Verification checks (V-1)

| Check | Command | Exit | Result |
| --- | --- | --- | --- |
| Repository tree | `python3 scripts/check_repository_tree.py` | 0 | 36 required directories and 15 required files all exist |
| Dependency boundaries | `python3 scripts/check_dependency_boundaries.py` | 0 | 0 sources scanned; both scanned paths hold no sources yet, reported as notes |
| Documentation links | `python3 scripts/check_doc_links.py` | 0 | 10 markdown files, 19 relative links, all resolve |

### Negative tests — do the checks actually fail?

A check that cannot fail is worthless, so each was exercised against a deliberate violation. All
temporary artifacts were removed afterwards and their removal was verified (`apps/api/app/domain/`
contains only `.gitkeep`; `packages/test-fixtures/` contains only `.gitkeep`).

| Check | Deliberate violation | Exit | Detected |
| --- | --- | --- | --- |
| Dependency boundaries | `import redis` and `from sqlalchemy import select` in `apps/api/app/domain/_probe.py` | 1 | Both reported with file and line |
| Repository tree | `packages/test-fixtures/` moved away | 1 | Missing directory reported by name |
| Documentation links | `docs/development/_probe.md` containing `[roto](no-existe.md)` | 1 | Broken link reported with file and line |

### Moved document integrity

`docs/architecture/README.md` is 53,888 bytes and `docs/architecture/PLAN_RSVP.md` is 66,782 bytes,
matching the sizes recorded before the move. **Limitation:** no pre-move checksum was captured, so this
establishes size equality and untouched-paths, not byte identity.

### Working-tree state

`git status --short` reported every path as untracked before staging (`?? .gitignore`, `?? CODEOWNERS`,
`?? CONTRIBUTING.md`, `?? README.md`, `?? apps/`, `?? docs/`, `?? infra/`, `?? odd/`, `?? packages/`,
`?? scripts/`, `?? services/`).

### Work-unit commit

| Field | Value |
| --- | --- |
| Hash | `d868ee1021858960b93d001fe5f94fcea93c97db` |
| Short | `d868ee1` |
| Branch | `main` |
| Parents | none — this is the root commit, so no prior branch could exist |
| Author | `RSVP Maintainers <maintainers@rsvp.invalid>` (repository-local placeholder identity; no Git identity was configured on this host) |
| Subject | `chore: bootstrap repository skeleton and module boundaries` |
| Diff | 41 files changed, 2928 insertions(+) |
| Working tree after commit | clean |

The three verification checks were re-run after the commit and again exited `0`.

## Blockers and notes

- Closed. The initial commit is `d868ee1`, a root commit on `main`. Because the repository had no prior
  commits, there was no branch to create before it; future packages should branch off `main` before the
  first write.
- The placeholder author identity is repository-local (`git config --local`). Replace it before the
  repository is published, and verify the `@rsvp-maintainers` placeholder in `CODEOWNERS` at the same time.
