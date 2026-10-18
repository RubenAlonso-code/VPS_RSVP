/**
 * Classifies a content-load failure so the reader can react to its cause instead of to
 * "anything threw" (cleanup round 3, P1 item 1). A server that answered with an HTTP status is
 * not an offline state: masking it would hide the real failure behind the offline copy.
 */
export type LoadFailureKind = "http" | "network";

export interface LoadFailure {
  kind: LoadFailureKind;
  status: number | null;
  message: string;
}

export function classifyLoadFailure(error: unknown): LoadFailure {
  // Classified by shape, not by the concrete ApiError class: consumers may partially mock the
  // api module, and "an Error with a numeric status" is the real contract on the wire.
  const status = (error as { status?: unknown } | null)?.status;
  if (error instanceof Error && typeof status === "number") {
    return { kind: "http", status, message: error.message };
  }
  return {
    kind: "network",
    status: null,
    message: error instanceof Error ? error.message : "Error desconocido.",
  };
}
