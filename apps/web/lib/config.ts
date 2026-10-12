/**
 * The runtime API base for browser calls (package F3-01).
 *
 * Empty by default: the browser calls the API same-origin through the Next.js rewrite proxy, so the
 * session cookie never crosses origins. `NEXT_PUBLIC_API_BASE_URL` exists for the rare deployment
 * where the proxy is bypassed on purpose.
 */
export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
