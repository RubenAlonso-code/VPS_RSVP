# Verification

Three checks in `scripts/` validate the repository skeleton and its boundaries. They exist because
`docs/architecture/PLAN_RSVP.md:160-171` names exactly these three as the verification method for
package F0-01: repository-tree check, dependency-boundary test, and documentation link check.

They require **Python 3 only**: no third-party packages, no network access, no running services. That is
deliberate, so they work before the Compose environment (F0-02) and the tooling package (F0-04) exist.

## Running them

```bash
make checks   # runs all three, as part of the gate
```

Individually:

```bash
python3 scripts/check_repository_tree.py
python3 scripts/check_dependency_boundaries.py
python3 scripts/check_doc_links.py
```

Each prints a report and exits `0` on success, non-zero on failure. They resolve paths relative to
their own location, so the working directory does not matter.

## `check_repository_tree.py`

**Validates** that every path required by the documented repository skeleton exists: the directories
listed in the "Repository Structure" section of [architecture/README.md](../architecture/README.md),
the decision records, and the verification scripts themselves.

**Failure means** the skeleton is incomplete and a later package depends on something that is missing.

This is a required-path check, not an exact-match check. An exact-match check would fail the first time
a legitimate new file was added, which would make it useless.

## `check_dependency_boundaries.py`

**Validates** that domain code contains no forbidden imports, as defined in
[dependency-rules.md](../architecture/dependency-rules.md). It scans `apps/api/app/domain/` for Python
imports and `packages/rsvp-engine/` for JavaScript and TypeScript imports.

Python imports are read from the parsed syntax tree, so names inside comments and string literals are
not reported, and a file that cannot be parsed produces a warning instead of crashing the check. Empty
directories pass with an explanatory note, so the check becomes meaningful the moment code appears.

**Failure means** a boundary was crossed. Move the import outward: declare a port in the domain and
implement it in an adapter.

## `check_doc_links.py`

**Validates** that relative Markdown links resolve. It scans `README.md`, `CONTRIBUTING.md`, and every
`*.md` file under `docs/`.

It ignores `http://`, `https://`, `mailto:`, and pure `#anchor` links. Reference-style links and
auto-links are not checked, and links written inside fenced code blocks are treated like any other link.

**Failure means** documentation points at a file that does not exist, or a link escapes the repository
root.

## What happens later

These checks are wired into `make checks`, which `make ci` runs and the CI workflow calls. Until F0-04
they ran by hand; now a boundary violation or a broken link fails the gate.
