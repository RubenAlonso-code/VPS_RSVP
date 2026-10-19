/**
 * The remappable reader-key core (F6-03, ADR 0036 D2/D5).
 *
 * A key binds to at most one action. A stored map that collides — two actions wanting the same
 * key, or a mapped key colliding with a backfilled default — cannot express the user's intent,
 * so it is discarded in favor of the defaults rather than guessed at. Modifier chords are not
 * supported (D2); a value carrying "+" is treated as invalid input.
 *
 * Persistence follows the device-id pattern: localStorage when available, in-memory otherwise,
 * with the honest cost that the preference does not survive a reload.
 */

export const READER_ACTIONS = [
  "toggle-play",
  "seek-forward",
  "seek-back",
  "speed-up",
  "speed-down",
  "open-traditional",
] as const;

export type ReaderKeyAction = (typeof READER_ACTIONS)[number];

export type ReaderKeymap = Record<ReaderKeyAction, string>;

export const DEFAULT_KEYMAP: ReaderKeymap = {
  "toggle-play": " ",
  "seek-forward": "ArrowRight",
  "seek-back": "ArrowLeft",
  "speed-up": "ArrowUp",
  "speed-down": "ArrowDown",
  "open-traditional": "t",
};

const STORAGE_KEY = "rsvp.reader_keymap.v1";

type KeymapEntry = Partial<Record<ReaderKeyAction, string>>;

function isValidBinding(value: unknown): value is string {
  return typeof value === "string" && value.length > 0 && !value.includes("+");
}

/** Resolve an event key to its action, or null when the map does not match it. */
export function actionForKey(key: string, map: ReaderKeymap): ReaderKeyAction | null {
  for (const action of READER_ACTIONS) {
    if (map[action] === key) {
      return action;
    }
  }
  return null;
}

/**
 * Sanitize a stored map: unknown actions dropped, invalid or chord values treated as missing,
 * missing actions backfilled with defaults. Any collision in the final bindings discards the
 * whole map — defaults are the only honest answer to a map that cannot express intent.
 */
export function sanitizeKeymap(candidate: unknown): ReaderKeymap {
  const entries: KeymapEntry = {};
  if (typeof candidate === "object" && candidate !== null) {
    const record = candidate as Record<string, unknown>;
    for (const action of READER_ACTIONS) {
      if (isValidBinding(record[action])) {
        entries[action] = record[action];
      }
    }
  }

  const bindings = READER_ACTIONS.map((action) => entries[action] ?? DEFAULT_KEYMAP[action]);
  const unique = new Set(bindings);
  if (unique.size !== bindings.length) {
    return { ...DEFAULT_KEYMAP };
  }
  return { ...DEFAULT_KEYMAP, ...entries };
}

export type RebindResult =
  | { ok: true; map: ReaderKeymap }
  | { ok: false; conflict: ReaderKeyAction };

/** Rebind one action; a key taken by a different action rejects and names it (S1). */
export function rebindKeymap(map: ReaderKeymap, action: ReaderKeyAction, key: string): RebindResult {
  for (const other of READER_ACTIONS) {
    if (other !== action && map[other] === key) {
      return { ok: false, conflict: other };
    }
  }
  return { ok: true, map: { ...map, [action]: key } };
}

/** Read a sanitized map from a storage-shaped object (Map-based stubs work in tests). */
export function loadKeymapFrom(storage: Pick<Storage, "getItem">): ReaderKeymap {
  try {
    return sanitizeKeymap(JSON.parse(storage.getItem(STORAGE_KEY) ?? "null"));
  } catch {
    return { ...DEFAULT_KEYMAP };
  }
}

/** Persist a map to a storage-shaped object. */
export function saveKeymapTo(map: ReaderKeymap, storage: Pick<Storage, "setItem">): void {
  storage.setItem(STORAGE_KEY, JSON.stringify(map));
}

let memoryKeymap: ReaderKeymap | null = null;

/** Browser entry point: localStorage when available, in-memory otherwise (ADR 0036 D5). */
export function loadKeymap(): ReaderKeymap {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw !== null) {
      return loadKeymapFrom(localStorage);
    }
    return memoryKeymap ?? { ...DEFAULT_KEYMAP };
  } catch {
    return memoryKeymap ?? { ...DEFAULT_KEYMAP };
  }
}

/** Browser entry point mirroring loadKeymap: persist, or keep in memory when storage refuses. */
export function saveKeymap(map: ReaderKeymap): void {
  try {
    saveKeymapTo(map, localStorage);
  } catch {
    memoryKeymap = map;
  }
}
