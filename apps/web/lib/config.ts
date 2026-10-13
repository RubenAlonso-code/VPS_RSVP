/**
 * The runtime API base for browser calls (package F3-01).
 *
 * Empty by default: the browser calls the API same-origin through the Next.js rewrite proxy, so the
 * session cookie never crosses origins. `NEXT_PUBLIC_API_BASE_URL` exists for the rare deployment
 * where the proxy is bypassed on purpose.
 */
export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

/**
 * The CSRF double-submit pair for cookie-authenticated writes (F3-06): the login response sets the
 * `rsvp_csrf` cookie and every unsafe request must echo it in the `X-CSRF-Token` header. Reading
 * the cookie here is safe by construction — the token exists to be echoed by same-origin JS.
 */
export function csrfWriteHeaders(extra?: Record<string, string>): Record<string, string> {
  if (typeof document === "undefined") {
    return extra ?? {};
  }
  const token = document.cookie
    .split("; ")
    .find((entry) => entry.startsWith("rsvp_csrf="))
    ?.split("=")[1];
  if (token === undefined || token === "") {
    return extra ?? {};
  }
  return { "X-CSRF-Token": token, ...(extra ?? {}) };
}
