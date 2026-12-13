# 0005. Single-entrypoint reverse proxy for the local stack

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

The documented configuration places the web client and the API behind one origin:
`APP_BASE_URL=http://localhost:8080` and `API_BASE_URL=http://localhost:8080/api`
(`docs/architecture/README.md`, section "Configuration"). The documented resource paths are already
prefixed (`GET /api/v1/documents/{document_id}/content`), so the prefix is part of the API's path
space rather than something the client strips.

The documents leave the choice of proxy open — `docs/architecture/README.md:131` names "Caddy,
Traefik, or Nginx" without deciding. Package F0-02 requires a reverse proxy in the local stack.

A second constraint comes from the deployment host. It must not rely on a host firewall, and `tailscaled`
already owns port 443 on the tailnet address. Publishing a TLS-terminating edge proxy would mean
competing for a port that is in use and exposing services on an interface that no host firewall is assumed to protect.

## Decision

Run **Caddy** as the single entrypoint of the local stack, listening on plain HTTP inside the Compose
network and published only on `127.0.0.1:8080`.

Routing:

- `/api/*` → `api:8000`, **prefix forwarded unchanged**, because the API serves its own `/api/...`
  paths.
- everything else → `web:3000`.

Caddy is chosen over Traefik and Nginx because the required behaviour is four lines of configuration
and a single small image; Traefik's dynamic-provider model and Nginx's templating both cost more than
this routing decision is worth.

**No public TLS and no edge exposure.** TLS and remote access are owned by `tailscale serve`, which
reaches the loopback binding. The proxy container never terminates certificates.

## Consequences

- Same-origin routing means session cookies work without CORS configuration or a second cookie domain.
- `/api` must stay a reserved prefix for the API; the web client cannot claim that path.
- The proxy is a local development concern with no TLS configuration. Production TLS is not modelled
  here and must be decided again when a public deployment exists.
- Traffic from the host is loopback-only. Reaching the stack from another machine requires
  `tailscale serve`; there is no other path, which is intentional: the design does not assume a host firewall.
- Caddy runs with `admin off` and `auto_https off`, so it holds no administrative state and emits no
  automatic-HTTPS warnings for a hostname it does not have.

## Sources

- `docs/architecture/README.md:131` — the proxy choice is left open: Caddy, Traefik, or Nginx.
- `docs/architecture/README.md:612` — the API serves `/api/v1/documents/{document_id}/content`.
- `docs/architecture/README.md:718-773` — `APP_BASE_URL` and `API_BASE_URL` establish the single origin.
- `docs/architecture/PLAN_RSVP.md:180-192` — F0-02 requires a reverse proxy in the local stack.
