/**
 * The service worker's pure decision core (F6-01, ADR 0034 D1/D2).
 *
 * Plain ESM on purpose: `public/sw/sw.js` (a module service worker) imports this file directly,
 * and vitest imports the same functions so the browser is never the first reviewer of the cache
 * rules. Nothing here touches DOM, fetch, or the Cache API — the SW shell wires the decisions to
 * the real APIs.
 */

/** Bump on every shell change that must invalidate the previous shell cache. */
export const SW_VERSION = "v1";

/** Every shell cache the SW owns starts with this prefix; cleanup deletes stale prefixes. */
export const SHELL_CACHE_PREFIX = "rsvp-shell-";

/** The shell cache name for a version (defaults to the current SW_VERSION). */
export function shellCacheName(version = SW_VERSION) {
  return `${SHELL_CACHE_PREFIX}${version}`;
}

/**
 * True when a URL is an authenticated API call: the SW must pass those straight to the network
 * and never put them in a cache (ADR 0034 D2). Query strings and nested paths are API paths;
 * sibling paths that merely start with "api" are not.
 */
export function isApiUrl(url) {
  return url.pathname === "/api" || url.pathname.startsWith("/api/");
}

/**
 * True for immutable hashed static assets a navigation may need offline. Runtime-caching these is
 * safe (content-addressed URLs) and never applies to API responses.
 */
export function shouldRuntimeCache(url) {
  return !isApiUrl(url) && url.pathname.startsWith("/_next/static/");
}

/**
 * Which existing caches to delete on activate: every stale shell-cache version. Foreign caches
 * (including the offline store's metadata caches) are not the SW's to manage.
 */
export function cachesToDelete(existingCacheNames, version = SW_VERSION) {
  const current = shellCacheName(version);
  return existingCacheNames.filter((name) => name.startsWith(SHELL_CACHE_PREFIX) && name !== current);
}

/**
 * Whether a cache belongs to this app's service worker (any shell-cache version). The logout
 * wipe (cleanup round 3, P1 item 3) deletes only owned caches: foreign caches are never ours to
 * manage, per the same rule the activate cleanup follows.
 */
export function isOwnedCacheName(name) {
  return typeof name === "string" && name.startsWith(SHELL_CACHE_PREFIX);
}
