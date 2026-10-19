/**
 * The offline download service's pure core (F6-01, ADR 0034 D3).
 *
 * A download walks the paginated content API into one offline payload and assembles it with the
 * playback tokens. The cursor walk and the assembly are pure: tests pin them with a fake fetch,
 * the DocumentLibrary action wires the real API client in.
 */
import type { ContentPageResponse, PlaybackTokensResponse } from "@/lib/api";
import { contentPage, playbackTokens } from "@/lib/api";

import type { OfflinePayload } from "./offline-store-core";
import { saveDownloadedDocument } from "./offline-store";

/** A server that never closes its pagination must not hang the download (D3 honesty). */
export class MaxContentPagesError extends Error {
  constructor(max: number) {
    super(`la descarga superó el máximo de ${max} páginas de contenido`);
    this.name = "MaxContentPagesError";
  }
}

/** A generous cap: a legitimately larger book needs a bumped limit, not a hung tab. */
export const MAX_CONTENT_PAGES = 1000;

/** A failure mid-cursor-walk is its own phase (round-3 finding 19): the UI names it instead of
 * folding it into one generic download failure. The original error's detail rides in the message. */
export class ContentWalkError extends Error {
  constructor(documentId: string, original: unknown) {
    const detail = original instanceof Error ? original.message : String(original);
    super(`la descarga falló al recorrer el contenido del documento ${documentId} (${detail})`);
    this.name = "ContentWalkError";
  }
}

/**
 * Walk the content pagination from the first page, concatenating every page's nodes. The first
 * call has no cursor; every following call uses the previously served `next_cursor`.
 */
export async function collectAllContentNodes(
  fetchPage: (cursor: string | undefined, documentId: string) => Promise<ContentPageResponse>,
  documentId: string,
): Promise<ContentPageResponse["nodes"]> {
  const all: ContentPageResponse["nodes"] = [];
  let cursor: string | undefined = undefined;
  for (let visited = 0; visited < MAX_CONTENT_PAGES; visited += 1) {
    const response = await fetchPage(cursor, documentId);
    all.push(...response.nodes);
    if (!response.has_more) {
      return all;
    }
    cursor = response.next_cursor ?? undefined;
    if (cursor === undefined) {
      // has_more without a cursor cannot be honored; treat it as the end instead of looping.
      return all;
    }
  }
  throw new MaxContentPagesError(MAX_CONTENT_PAGES);
}

/** Assemble one offline payload from the fetched pieces (the store validates again on write). */
export function buildOfflinePayload(input: {
  documentId: string;
  title: string;
  /** The document's language, as the content pages serve it (the tokens endpoint has none).
   * Absence stays null: the payload never invents a default (cleanup round 3, P1 item 4). */
  language: string | null;
  nodes: ContentPageResponse["nodes"];
  tokensResponse: PlaybackTokensResponse;
}): OfflinePayload {
  return {
    document_id: input.documentId,
    title: input.title,
    language: input.language,
    nodes: input.nodes,
    tokens: input.tokensResponse.tokens as unknown[],
    version: input.tokensResponse.version,
    version_id: input.tokensResponse.version_id,
    downloaded_at: new Date().toISOString(),
  };
}

/**
 * Download one document for offline reading (the library action, ADR 0034 D3/D4): walk the
 * content pagination, fetch the playback tokens, and store the validated payload. Quota and
 * shape gates live in the store; failures here propagate to the UI as typed errors.
 */
export async function downloadDocumentForOffline(
  baseUrl: string,
  documentId: string,
  title: string,
): Promise<void> {
  // The content pages carry the language; absence is propagated honestly (cleanup round 3,
  // P1 item 4): an unknown language is stored as null, never invented as a hardcoded default.
  let language: string | null = null;
  // A mid-walk failure is its own phase (round-3 finding 19): wrapped so the UI can name it.
  // MaxContentPagesError is already typed — it passes through unwrapped.
  const nodes = await collectAllContentNodes(async (cursor, id) => {
    const response = await contentPage(baseUrl, id, cursor);
    if (language === null && response.language) {
      language = response.language;
    }
    return response;
  }, documentId).catch((error: unknown) => {
    if (error instanceof MaxContentPagesError) {
      throw error;
    }
    throw new ContentWalkError(documentId, error);
  });
  const tokensResponse = await playbackTokens(baseUrl, documentId);
  await saveDownloadedDocument(
    buildOfflinePayload({ documentId, title, language, nodes, tokensResponse }),
  );
}
