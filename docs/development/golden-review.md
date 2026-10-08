# Golden review guide

A golden file is a claim about behaviour, committed to the repository. When a parser changes, the diff of
its golden files *is* the reviewable statement of what changed. This guide says how to review one.

Source of the requirement: `docs/architecture/PLAN_RSVP.md`, F0-05 steps ("review rules for golden
updates") and the plan's own rule that "a golden update must be reviewed as a behaviour change, not
accepted automatically".

## The rule

**A golden update is a behaviour change. Regenerate it, then review the diff, then commit it.** Never
accept a regenerated golden because the tests were failing.

The list below is the whole point. A golden diff that nobody reads is a test that silently changed its own
expectation, and a test that edits its expectations cannot fail.

## Reviewing a golden diff

1. **Is the change intended?** Name the behaviour that changed and why. "The parser is better now" is not
   an answer; "headings are now emitted as their own nodes rather than folded into the following
   paragraph" is.

2. **Is the change confined to what was intended?** Look for collateral edits. A change to one parser
   that also rewrites twenty unrelated documents is a signal that something is not deterministic, or that
   a shared helper changed.

3. **Is it a regression?** A golden diff can make a test pass while making the product worse. Removed
   tokens, collapsed nodes, and lost source spans are all easy to miss in a large diff and all mean
   something was dropped.

4. **Are the format invariants still satisfied?** `packages/test-fixtures/golden/FORMAT.md` lists them:
   contiguous token indices, node references that resolve, spans that slice back to their own text,
   ordered non-overlapping nodes. The tests check these, but a reviewer should know they are the
   contract.

5. **Is the source span still traceable?** Source traceability is a Phase 1B acceptance criterion. If a
   token's span no longer matches its text, the model has become an assertion about content rather than a
   traceable derivation of it.

6. **Did the fixture change instead of the code?** If a golden moved because the *fixture* moved, that is
   a fixture change and needs the same scrutiny: the fixture has a digest in the manifest, and the
   manifest is regenerated and reviewed alongside.

## Mechanics

```bash
python3 packages/test-fixtures/builders.py                     # rebuild the golden example
python3 packages/test-fixtures/tools/build_manifest.py         # rebuild the manifest digests
python3 packages/test-fixtures/tests/test_fixtures.py          # verify
git diff packages/test-fixtures                                # review, do not skim
```

`make test` runs the same tests. A golden diff that arrives without a regenerated manifest digest, or the
other way round, fails the tests rather than passing half-checked.

## What is not covered yet

There are no parser-produced goldens: extraction arrives in Phase 1B, so this package ships one
hand-built example that defines the format and proves it is buildable. When real goldens arrive, their
review follows this guide unchanged, and the golden files will usually be much larger than the fixture
that produced them. A large diff is a reason to slow down, not a reason to accept.
