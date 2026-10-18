"use client";

import { useEffect } from "react";

/**
 * Registers the service worker once on the client (F6-01, ADR 0034 D1).
 *
 * A module worker on purpose: public/sw/sw.js imports its decision core, so the SW ships real
 * modules instead of a duplicated blob. Registration is idempotent; the update flow is the
 * browser's (skipWaiting on install, stale-cache cleanup on activate).
 */
export default function ServiceWorkerRegistrar() {
  useEffect(() => {
    if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
    const register = () => {
      navigator.serviceWorker.register("/sw/sw.js", { type: "module" }).catch(() => {
        // An unavailable SW (rare origin, private mode) degrades to the online-only app.
      });
    };
    if (document.readyState === "complete") {
      register();
      return;
    }
    window.addEventListener("load", register, { once: true });
    return () => window.removeEventListener("load", register);
  }, []);

  return null;
}
