"use client";

import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";

import { logout } from "@/lib/api";
import { wipeOfflineStore, wipeServiceWorkerCaches } from "@/lib/offline-store";

/**
 * The account exit (F6-01, ADR 0034 D6): sign out wipes local state before clearing the session —
 * the offline store first, then every SW-owned cache, then the (idempotent) logout API. The
 * server cannot reach an already-downloaded copy; the wipe on the device the user controls is
 * the honest mitigation.
 */
export function LogoutButton() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);

  const handleLogout = useCallback(async () => {
    setBusy(true);
    try {
      await wipeOfflineStore();
      await wipeServiceWorkerCaches();
      await logout("");
      router.push("/login");
    } finally {
      setBusy(false);
    }
  }, [router]);

  return (
    <button type="button" disabled={busy} onClick={() => void handleLogout()}>
      {busy ? "Saliendo…" : "Salir"}
    </button>
  );
}
