"use client";

import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";

import { logout } from "@/lib/api";
import { t } from "@/lib/i18n-core";
import { API_BASE_URL } from "@/lib/config";
import { useUiLocale } from "@/lib/ui-locale";
import { wipeOfflineStore, wipeServiceWorkerCaches } from "@/lib/offline-store";
import { wipeSyncStore } from "@/lib/sync-store";

/**
 * The account exit (F6-01, ADR 0034 D6): sign out wipes local state before clearing the session —
 * the offline store first, then every SW-owned cache, then the (idempotent) logout API. The
 * server cannot reach an already-downloaded copy; the wipe on the device the user controls is
 * the honest mitigation.
 */
export function LogoutButton() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { locale } = useUiLocale();

  const handleLogout = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await wipeOfflineStore();
      await wipeSyncStore(); // the pending-mutation queue is local state too (F6-01 D6, F6-02)
      await wipeServiceWorkerCaches();
      await logout(API_BASE_URL); // the same-origin base, named instead of an opaque ""
      router.push("/login");
    } catch (err) {
      // A failed wipe or logout must reach the user (cleanup round 3, P1 item 2): swallowing it
      // would leave local state unexplained while the session stays open. Navigation stays off —
      // the session was not cleared.
      setError(err instanceof Error ? err.message : t(locale, "library.unknownError"));
    } finally {
      setBusy(false);
    }
  }, [locale, router]);

  return (
    <>
      {error !== null && <p role="alert">{t(locale, "logout.errorPrefix", { message: error })}</p>}
      <button type="button" disabled={busy} onClick={() => void handleLogout()}>
        {busy ? t(locale, "logout.busy") : t(locale, "logout.button")}
      </button>
    </>
  );
}
