# 0006. Object storage provider: Garage instead of MinIO

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

The architecture names MinIO as the local S3-compatible object store, and the configuration
contract fixes `OBJECT_STORAGE_ENDPOINT=http://minio:9000` with the bucket `rsvp-private`
(`docs/architecture/README.md`, sections "Storage Policy" and "Configuration").

During F0-02 the MinIO images proved to be unobtainable from this host. The evidence:

| Check | Result |
| --- | --- |
| `docker pull minio/minio:latest` | `pull access denied ... repository does not exist or may require 'docker login'` |
| Anonymous registry token with scope `repository:minio/minio:pull`, then manifest request | HTTP 401 |
| `docker manifest inspect minio/mc:latest` | fails |
| `docker pull quay.io/minio/minio:latest` | `401 UNAUTHORIZED` |
| Control: `library/alpine`, `library/postgres`, `library/redis`, `library/caddy` | HTTP 200, and `docker manifest inspect caddy:2-alpine` succeeds |
| Control: the F0-02 image build | pulled `python:3.12-slim` and `node:22-alpine` successfully |

Network access, rate limiting, and general registry authentication are therefore ruled out: the
failure is specific to the `minio/*` images. The cause was not established further, and this record
deliberately does not guess at it.

`bitnamilegacy/minio` was available and would have preserved the product, but it is an archived
namespace that receives no security updates. Introducing an unmaintained dependency as the storage
foundation of a platform intended for a production pilot was judged the worse trade.

## Decision

Use **Garage** (`dxflrs/garage`, v1.0.1) as the S3-compatible object store for the local stack.

The **application-facing contract is deliberately unchanged**: the `OBJECT_STORAGE_*` variable names,
the bucket name, the region, the path-style setting, and the access/secret key pair all keep their
documented meaning. Only the service host changes, from `minio:9000` to `garage:3900`.

Supporting decisions:

- **Static image, separate bootstrap image.** The Garage image is a static image with no shell, so a
  multi-step one-shot bootstrap cannot run inside it. `infra/storage/Dockerfile` pairs the statically
  linked `/garage` binary with an Alpine shell. Static linkage was verified with `ldd` before relying
  on Alpine.
- **Deterministic credentials.** `garage-init` imports the application key from the credentials in
  `.env` rather than letting Garage generate one the application would never learn about. An
  application and its storage service that disagree about credentials is a defect waiting for
  Phase 1A.
- **Single node, one replica.** `replication_factor = 1` and `consistency_mode = "consistent"`. This
  is a local development stack, and pretending otherwise would add failure modes without value.

## Consequences

- The documentation's `minio:9000` endpoint, the MinIO bucket-bootstrap mechanism, and the MinIO
  console no longer exist in this stack. A reader following the upstream documents will look for
  things that are not here; this record and the task file are the pointer.
- Garage's operations differ from MinIO's: cluster layout assignment before first use, `garage
  bucket` and `garage key` instead of `mc`, and an admin API on 3903 instead of a web console.
- The storage service is a live, maintained dependency rather than an archived one.
- If `minio/minio` becomes obtainable again, or a licensed registry is adopted, reverting is a
  contained change: one service definition, one bootstrap script, and the endpoint host.
- **This record must be revisited before any non-local environment exists.** The plan assumes MinIO
  in its deployment sections, and that assumption is now wrong rather than merely unverified.

## Sources

- `docs/architecture/README.md:128` — S3-compatible object storage, MinIO locally, for originals and derived artifacts.
- `docs/architecture/README.md:739-745` — `OBJECT_STORAGE_ENDPOINT=http://minio:9000`, bucket `rsvp-private`, path-style.
- `docs/architecture/PLAN_RSVP.md:180-192` — F0-02 requires the storage service in the local stack, with a bucket bootstrap.
- Empirical commands and their results, recorded in the table above.
