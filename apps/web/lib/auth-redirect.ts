/**
 * Session-loss handling for page-level loads (CHECK 1.6/1.7, 2026-10-28).
 *
 * A 401 from an auth-required load means the session is absent, expired, or revoked: the page must
 * not render the raw API error and an upload form to an unauthenticated visitor. The caller
 * redirects to `/login`. Every other failure stays on the page with its own message.
 */

import { ApiError } from "./api";

export function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

export function loginPath(): string {
  return "/login";
}

export function redirectToLogin(): void {
  window.location.assign(loginPath());
}
