/**
 * The offline store's pure decision core (F6-01, ADR 0034 D3/D4).
 *
 * Plain rules a browser cannot be the first reviewer of: what one downloaded document looks like,
 * how it is keyed, and whether a payload fits the storage budget. The IndexedDB wrapper
 * (`offline-store.ts`) stays thin and defers every decision to this module.
 */

/** One IndexedDB database for everything offline (F6-02 grows into it later). */
export const OFFLINE_DB_NAME = "rsvp-offline";

/** Bump when a payload schema change requires migrating or wiping stored documents. */
export const OFFLINE_DB_VERSION = 1;

/** The single object store: one entry per downloaded document, keyed by document id. */
export const DOCUMENTS_STORE = "documents";

/** The storage budget's guard line: usage plus a new payload may not pass this fraction. */
export const QUOTA_HEADROOM = 0.9;

/** One downloaded document: exactly what offline reading consumes, nothing more. */
export interface OfflinePayload {
  document_id: string;
  title: string;
  language: string | null;
  /** Canonical nodes from the document's content pages (traditional reading). */
  nodes: unknown[];
  /** Playback tokens in presentation order (fixed-RSVP playback, F3-03). */
  tokens: unknown[];
  /** The canonical version the download was taken from (F3-05 anchor semantics offline). */
  version: number;
  /** The version id the anchors pin against (F3-05 `?at=` semantics offline); payloads saved
   * before this field existed normalize to null — an offline anchor then stays unpinned
   * honestly (round-3 finding 27). */
  version_id: string | null;
  downloaded_at: string;
}

/** A payload that cannot be a download entry: refuse it before it reaches IndexedDB. */
export class OfflinePayloadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OfflinePayloadError";
  }
}

/** Documents key by their id alone: one download per document, replaces on re-download. */
export function makeDocumentKey(documentId: string): string {
  return documentId;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value !== "";
}

/** Validate and narrow one download payload; the wrapper writes only validated entries. */
export function validatePayload(value: unknown): OfflinePayload {
  if (typeof value !== "object" || value === null) {
    throw new OfflinePayloadError("download payload must be an object");
  }
  const candidate = value as Record<string, unknown>;
  if (!isNonEmptyString(candidate.document_id)) {
    throw new OfflinePayloadError("download payload needs a non-empty document_id");
  }
  if (!isNonEmptyString(candidate.title)) {
    throw new OfflinePayloadError("download payload needs a non-empty title");
  }
  if (!Array.isArray(candidate.nodes)) {
    throw new OfflinePayloadError("download payload needs a nodes array");
  }
  if (!Array.isArray(candidate.tokens)) {
    throw new OfflinePayloadError("download payload needs a tokens array");
  }
  if (!isNonEmptyString(candidate.downloaded_at)) {
    throw new OfflinePayloadError("download payload needs a downloaded_at timestamp");
  }
  if (
    typeof candidate.version !== "number" ||
    !Number.isSafeInteger(candidate.version) ||
    candidate.version <= 0
  ) {
    throw new OfflinePayloadError("download payload needs a positive version number");
  }
  const language = candidate.language;
  return {
    document_id: candidate.document_id,
    title: candidate.title,
    language: typeof language === "string" ? language : null,
    nodes: candidate.nodes,
    tokens: candidate.tokens,
    version: candidate.version,
    version_id: typeof candidate.version_id === "string" ? candidate.version_id : null,
    downloaded_at: candidate.downloaded_at,
  };
}

/** The payload's serialized size in bytes — the unit the quota decision reasons about. */
export function payloadBytes(payload: OfflinePayload): number {
  return new TextEncoder().encode(JSON.stringify(payload)).length;
}

export interface StorageEstimate {
  usage: number;
  quota: number;
}

/**
 * Whether a payload of `sizeBytes` fits the device budget (ADR 0034 D4): usage plus the payload
 * must stay inside the headroom guard line, and an unusable estimate (no quota) refuses.
 */
export function quotaDecision(estimate: StorageEstimate, sizeBytes: number): "fits" | "insufficient" {
  if (!Number.isFinite(estimate.quota) || estimate.quota <= 0) {
    return "insufficient";
  }
  const guardLine = estimate.quota * QUOTA_HEADROOM;
  return estimate.usage + sizeBytes <= guardLine ? "fits" : "insufficient";
}
