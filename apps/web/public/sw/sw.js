/**
 * The RSVP service worker (F6-01, ADR 0034).
 *
 * Deliberately boring: a versioned shell cache over precached core URLs plus immutable static
 * assets, network-first navigations with a cached-shell fallback, and a hard passthrough for
 * every /api/* request (D2 — authenticated responses are never stored under SW control). All
 * decision rules live in sw-core.mjs, which vitest reviews before any browser does.
 */
import { cachesToDelete, isApiUrl, shouldRuntimeCache, shellCacheName } from "./sw-core.mjs";

const SHELL_CACHE = shellCacheName();

/** The offline shell: the app root, the login page, and the PWA metadata assets. */
const PRECACHE_URLS = [
  "/",
  "/login",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(PRECACHE_URLS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(cachesToDelete(names).map((name) => caches.delete(name)));
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isApiUrl(url)) return; // D2: authenticated APIs always go to the network, never a cache.
  if (shouldRuntimeCache(url)) {
    event.respondWith(cacheFirst(request));
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith(networkFirstNavigation(request));
  }
});

/** Immutable static assets: the cache is authoritative, the network refreshes it. */
async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) {
    const cache = await caches.open(SHELL_CACHE);
    await cache.put(request, response.clone());
  }
  return response;
}

/** Navigations: network first so upgrades land, cached shell when offline. */
async function networkFirstNavigation(request) {
  try {
    return await fetch(request);
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;
    const shell = await caches.match("/");
    if (shell) return shell;
    return new Response("offline", { status: 503, headers: { "Content-Type": "text/plain" } });
  }
}
