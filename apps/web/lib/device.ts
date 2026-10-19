/**
 * The stable per-device identifier (F3-04, now shared by the readers and the sync loop — F6-02).
 *
 * Opaque to the server. Storage can be unavailable (private mode, disabled): an in-memory
 * fallback keeps the session working, with the honest cost that the identity does not survive a
 * reload (review advisory localstorage-guard).
 */

let memoryDeviceId: string | null = null;

export function ensureDeviceId(): string {
  const key = "rsvp.device_id";
  try {
    const existing = localStorage.getItem(key);
    if (existing !== null) {
      return existing;
    }
    const created = crypto.randomUUID();
    localStorage.setItem(key, created);
    return created;
  } catch {
    memoryDeviceId ??= crypto.randomUUID();
    return memoryDeviceId;
  }
}
