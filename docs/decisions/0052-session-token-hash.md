# ADR 0052: session tokens are stored only as SHA-256 hashes

Date: 2026-10-28 · Status: accepted · Related: CHECK.md section-1 security finding (2026-10-28), ADR 0046 (auth hardening)

## Context

The `rsvp_session` cookie value was literally `sessions.id`. Session resolution was a primary-key
lookup, so the presented credential and the stored identifier were the same string — and anyone who
read the database or a backup held every live session, for the full 12-hour TTL.

## Decision

- The presented token is a random value issued at login; only `sha256(token)` reaches storage
  (`sessions.token_hash`, unique index).
- `sessions.id` becomes a purely internal identifier: it never leaves the server, and presenting it
  no longer authenticates (the resolution path is a token-hash lookup only).
- Migration 0017 backfills `token_hash = sha256(id::text)` — the id was the presented token before
  the change, so cookies already in browsers keep working across the deploy. The `id::text` byte
  form matches the application's `hashlib.sha256(token.encode()).hexdigest()` exactly.
- Bearer and cookie paths resolve identically; revocation (single and bulk) works on the same
  token-hash lookup.

## Consequences

- A database or backup leak no longer yields usable sessions.
- Sessions issued *before* the deploy still depend on tokens that were stored in plaintext in old
  backups; the 12-hour absolute TTL bounds that exposure, and operators can clear active rows to
  force re-login if they prefer.
- A downgrade drops the hash column and thereby invalidates every session issued since the upgrade
  (users re-login). Plaintext tokens are not recoverable by design.
