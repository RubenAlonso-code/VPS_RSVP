# Test fixtures

Safe, synthetic documents and the vocabulary that describes them. This package exists so that Phase 1B
has something trustworthy to parse and a defined way to compare results.

## Contents

| Path | What it is |
| --- | --- |
| `manifest.json` | Generated inventory: every fixture, its provenance, and the policy outcome it should produce |
| `taxonomy.json` | The adversarial classes, including the ones deliberately not stored here |
| `schema/` | The published shapes of both documents |
| `fixtures/` | The documents themselves: `txt/`, `markdown/`, `html/` |
| `golden/` | The canonical golden format, its specification, and one worked example |
| `builders.py` | Reference builders for golden documents |
| `validators.py` | Schema subset validator, PII scanner, secret scanner |
| `tools/` | Generators for the byte-exact fixtures and for the manifest |
| `tests/` | The verification the plan names for F0-05 |

## Nothing here is real

Every fixture was authored for this repository, is licensed `CC0-1.0`, and contains no personal data.
Domains used in hostile fixtures end in `.invalid`, which is reserved and can never resolve, so no
fixture can reach a real host even if something follows its links.

The manifest states this per fixture rather than relying on the reader to believe it, and the tests
enforce it three ways: the schema only accepts `contains_private_data: false`, a PII scanner runs over
every file, and a secret scanner runs over every file. Both scanners have their own tests, because a
scanner that cannot fail proves nothing.

## Adding a fixture

1. Write the file under `fixtures/<format>/`.
2. If it must be byte-exact, add it to `tools/generate_fixtures.py` instead, and run that script. A byte
   order mark or a CRLF typed into an editor is a byte order mark that may not survive.
3. Add an entry to `tools/build_manifest.py` with its taxonomy classes, expected policy outcome, and
   provenance.
4. Run `python3 packages/test-fixtures/tools/build_manifest.py`. The digest and size are computed, never
   typed.
5. Run `python3 packages/test-fixtures/tests/test_fixtures.py`.

`.gitattributes` marks the fixture tree `-text`, so git does not normalise line endings or encodings on
checkout. Without that, the CRLF and BOM fixtures would depend on each client's `core.autocrlf`.

## Adversarial classes

`taxonomy.json` lists the hostile inputs the pipeline must have an answer for, each with the risk it
poses. Classes that need binaries are **not** stored here: F0-05's risk note requires keeping binary
fixtures out of history, so each carries a reproducible recipe instead, and the tests fail if an
uncommitted class has no recipe.

Every fixture declares `expected_policy_outcome`: `accepted`, `accepted_after_sanitization`, or
`rejected`. A hostile file without a stated expected outcome is not a test, it is an observation.

## The manifest is generated

`tools/build_manifest.py` holds the metadata; `manifest.json` carries computed digests. The tests
regenerate the manifest and compare it byte for byte, so editing a digest by hand fails rather than
misleads. Same discipline as the API contract, for the same reason.

## Known limits

Both scanners are heuristics. They detect email addresses, long digit runs, grouped identifiers,
IBAN-like and phone-like strings, and personal-data markers; and credentials by known prefixes, private
key blocks, and entropy. They do **not** detect names, addresses, or personal data inside ordinary
narrative, which is the largest blind spot. That is why the manifest also requires a declared
`contains_private_data` field, and why adding a fixture is a reviewed change rather than a copy-paste.
