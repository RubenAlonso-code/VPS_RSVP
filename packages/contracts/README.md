# Contracts

Generated API types and the reviewed OpenAPI specification.

## Contents

| Path | Committed? | Meaning |
| --- | --- | --- |
| `openapi.json` | yes | The canonical specification, generated from the API. The reviewed artifact. |
| `generated/api.d.ts` | yes | TypeScript types generated from `openapi.json`. Consumed by `apps/web`. |
| `fixtures/` | yes | Spec pairs used to test the compatibility check. Not product contracts. |
| `tests/` | yes | Tests for the compatibility check. Standard library only. |

## The rule

**Never hand-edit `generated/`, and never hand-edit `openapi.json`.** Both are produced. An edit is
overwritten by the next `make contracts`, and `make contracts-check` fails in between.

To change the contract, change the API, then:

```bash
make contracts        # regenerate openapi.json from the running application definition
make client           # regenerate generated/api.d.ts
make contracts-check  # drift check plus compatibility classification
```

## What generates what

```text
apps/api (FastAPI)  --make contracts-->  packages/contracts/openapi.json
openapi.json        --make client------>  packages/contracts/generated/api.d.ts
                                            |
                                            +--> apps/web, via the "@rsvp/contracts" path mapping
```

`apps/api/app/contract/export.py` writes the canonical document to stdout and runs inside the API
container, so the host needs no Python dependencies.

## Specifying event schemas

Reserved, and deliberately empty. The plan's objective for F0-03 names event schemas alongside the
typed client, but SSE and client-event payloads have no producer until Phase 1A. Schemas written
without a consumer would encode guesses as contract, so the place is reserved and the gap is recorded
in `odd/tasks/f0-03-api-contract-workflow.md`.

## Compatibility rules

The classification ruleset, its blind spots, and how a breaking change is authorised are in
[../../docs/architecture/api-contract.md](../../docs/architecture/api-contract.md).
