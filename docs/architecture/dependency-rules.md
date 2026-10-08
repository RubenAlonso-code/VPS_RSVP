# Dependency rules

The rules are stated by `docs/architecture/PLAN_RSVP.md:166`. The intent behind them is stated by
`docs/architecture/README.md:141` and `docs/architecture/README.md:165`.

## Rules

1. **Domain → ports.** The domain layer defines the interfaces it needs and depends on nothing outward.
2. **Adapters → domain/application.** Database, storage, extractor, model-provider, and queue
   implementations depend on the domain and application layers, never the reverse.
3. **Transports → application.** HTTP, SSE, and WebSocket handlers call application use cases; they do
   not reach into adapters or domain internals.

Dependencies point inward. From `docs/architecture/README.md:165`:

> Dependencies point inward toward domain contracts. Extractors, model providers, storage clients, and
> Celery tasks are adapters. Domain services do not import HTTP handlers, ORM sessions, or provider
> SDKs directly.

## Enforcement consequence

**Domain code must not import HTTP frameworks, ORM or database drivers, Celery, or provider SDKs.**

This is checked mechanically by `scripts/check_dependency_boundaries.py`, which scans:

| Scanned path | File types | Purpose |
| --- | --- | --- |
| `apps/api/app/domain/` | `.py` | Domain layer of the modular monolith |
| `packages/rsvp-engine/` | `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs` | Deterministic timing library |

The lists below are the exact lists the check uses. Documentation and enforcement must agree: changing
one means changing the other.

### Forbidden in `apps/api/app/domain/`

```text
fastapi, starlette, uvicorn, flask, django,
sqlalchemy, alembic, asyncpg, psycopg, psycopg2,
celery, kombu, redis,
boto3, botocore, minio,
openai, anthropic, google.generativeai,
httpx, aiohttp, requests,
transformers, spacy, torch
```

### Forbidden in `packages/rsvp-engine/`

```text
react, react-dom, next, express, fastify, axios, @prisma/client, socket.io
```

The timing library must stay deterministic and framework-free, because playback runs locally on the
client and is driven by a versioned timing plan (see
[0004-local-rsvp-playback.md](../decisions/0004-local-rsvp-playback.md)).

## Matching semantics

A Python import matches when the imported module equals a forbidden entry, or begins with it followed
by a dot, so `redis` matches `redis.asyncio`. Imports are read from the parsed syntax tree, so names
inside comments and string literals are not reported, and a file that cannot be parsed produces a
warning instead of crashing the check.

A JavaScript or TypeScript import matches when the module specifier equals a forbidden entry, or begins
with it followed by a slash.

## When the check fails

The report names the file, line, and offending module. Move the import outward: declare an interface
(port) in the domain and implement it in an adapter under `apps/api/app/adapters/`.

## Relation to other packages

The check runs on the standard library only, so it works before the toolchain exists. Wiring it into
`make` and CI belongs to **F0-04**.
