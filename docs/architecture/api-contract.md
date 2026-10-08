# API contract conventions

This document defines the conventions that the OpenAPI document must follow. The document itself is
generated from the application and committed at `packages/contracts/openapi.json`; it is the reviewed
source for typed clients.

Source of the requirement: `docs/architecture/PLAN_RSVP.md`, F0-03.

## Single source of truth

FastAPI produces the specification. Nothing else does. The committed file is a build artifact that is
reviewed like source:

```bash
make contracts        # regenerate packages/contracts/openapi.json
make contracts-check  # verify it has not drifted, then check compatibility
```

A change to the API that is not accompanied by a regenerated contract fails `make contracts-check`.

`packages/contracts/generated/` holds generated client types. **Generated files are never hand-edited.**
A change to a generated file is made by changing the API or the generator.

## Path and versioning scheme

| Element | Rule |
| --- | --- |
| Prefix | Every product resource lives under `/api/v1/`. |
| Operational endpoints | `/api/healthz` is not versioned. It is an operational probe, not a product resource. |
| Version number | `API_CONTRACT_VERSION`, reported as `info.version`. |
| Prefix version | The `v1` in the path. It changes only when the prefix changes. |

There are deliberately **two** version markers, and they answer different questions:

- `API_CONTRACT_VERSION` answers "is this the same contract?" Bumping it is the explicit act that
  permits a breaking change. The compatibility check fails on a breaking change with an unchanged
  value, and passes when it moved, listing the breaking changes loudly.
- `v1` in the path answers "which incompatible generation of the API is this?" It changes when clients
  must be migrated to a different path space.

Additive and compatible changes are released by regenerating the contract. They do not require a
version bump.

## Error envelope

Every failure returns exactly this shape, whatever the status code:

```json
{
  "error": {
    "code": "validation_error",
    "message": "The request failed validation.",
    "details": [
      { "field": "body.upload_bytes", "issue": "Input should be a valid integer" }
    ]
  },
  "request_id": "d0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0"
}
```

Rules:

- `code` is stable and machine-readable. **Clients branch on `code`, never on `message`.** Removing or
  renaming a code is a breaking change and must be versioned.
- `message` is human-readable, safe to display, and never contains internals: no stack traces, no SQL,
  no broker or queue names, no file paths. A traceback stays in the logs, joined to the request by
  `request_id`.
- `details` is empty when the failure is not field-specific.
- `request_id` is always present, and always matches the `X-Request-ID` response header.

The envelope is declared on the application, so it appears as the `default` response of every
operation in the generated contract. A client generator that cannot see the failure shape produces a
client that cannot handle failures.

The HTTP status code keeps its own meaning. The envelope is an addition, not a replacement.

## Request identifiers

| Aspect | Rule |
| --- | --- |
| Header | `X-Request-ID`, on every request and every response. |
| Inbound value | Accepted when it matches `[A-Za-z0-9._:-]{1,128}`; generated otherwise. |
| Storage | On the request state, and in every log line for the request. |
| In failures | Embedded in the error envelope. |

An inbound identifier is untrusted input: it ends up in log lines and response headers, so it is
validated rather than echoed.

## Identifiers

- Every externally visible identifier is **opaque**: a UUID or ULID rendered as a string, never a
  sequential integer and never a database key.
- Identifiers are stable. A replacement document is a **new** identifier with its own version, not a
  mutated one, because canonical content and versions are immutable and user activity is separate.
- Identifiers are described in the contract with `format: uuid` where they are UUIDs.

## Pagination cursors

- Collection endpoints return `items` and an optional `next_cursor`.
- A cursor is an **opaque, base64url-encoded token**. Its contents are not part of the contract and
  clients must not parse or construct one.
- No offset or page-number pagination. Offsets over mutable collections skip or repeat rows.
- An absent `next_cursor` means the last page.
- An invalid or expired cursor is a `400 bad_request`, not an empty page.

## Idempotency

- Unsafe, retryable operations accept `Idempotency-Key`.
- The server stores the key together with the outcome for a bounded window and replays that outcome on
  a repeat, rather than performing the work twice.
- The same key with a **different** body is a `409 conflict`.
- The key is required where a retry could duplicate expensive or visible work: uploads, ingestion,
  enrichment, exports, and deletion.

## Conditional requests

- Mutable and versioned resources return `ETag`.
- Clients send `If-Match` to update or delete a specific version.
- A mismatch is `412 precondition_failed`, never a silent overwrite. Annotation conflicts are surfaced
  rather than resolved by last-write-wins.
- `If-None-Match` is supported for cache validation on immutable content.

## Review rules

- **Avoid exposing internals.** No database table or column names, no broker, queue, or task names, no
  storage keys, no internal service hostnames in paths, parameters, or schema property names.
- **Named schemas, not anonymous objects.** A schema that appears in more than one place gets a name,
  so it can be referenced from the generated client and diffed by the compatibility check.
- **No hand-edited generated clients.** See above.
- **A new error code is a contract change.** Add it deliberately, and expect the check to notice.
- **Blind spots are declared.** `make contracts-check` prints what the compatibility check cannot see.
  Those gaps are residual review responsibility, not a guarantee.

## What the compatibility check does not detect

The check prints this list on every run. Treat it as the part of the review the tooling does not cover:

- composition inside `oneOf` / `anyOf` / `allOf`
- numeric and string limits (`minimum`, `maximum`, `minLength`, `maxLength`)
- `pattern` changes
- `description`, `summary`, and `example` changes, which are intentionally ignored as non-behavioural
- anything inside a `$ref` deeper than the configured recursion limit
