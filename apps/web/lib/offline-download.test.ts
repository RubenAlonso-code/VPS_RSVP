/**
 * Decision tests for the offline download service's pure core (F6-01, ADR 0034 D3).
 *
 * The download walks the paginated content API into one offline payload. The cursor walk and the
 * payload assembly are pure — a fake fetch pins them without a browser.
 */
import { describe, expect, it, vi } from "vitest";

import {
  buildOfflinePayload,
  collectAllContentNodes,
  ContentWalkError,
  downloadDocumentForOffline,
  MaxContentPagesError,
} from "./offline-download";

vi.mock("@/lib/api", () => ({
  contentPage: vi.fn(),
  playbackTokens: vi.fn(),
}));
vi.mock("@/lib/offline-store", () => ({
  saveDownloadedDocument: vi.fn(),
}));

import { contentPage, playbackTokens } from "@/lib/api";
import type { ContentPageResponse, PlaybackTokensResponse } from "@/lib/api";
import { saveDownloadedDocument } from "@/lib/offline-store";
import type { OfflinePayload } from "./offline-store-core";

const NODE = {
  type: "paragraph",
  stable_id: "node-1",
  ordinal: 0,
  normalized_text: "hola",
  original_text: "hola",
  span: { start: 0, end: 4 },
};

function page(nodes: unknown[], hasMore: boolean, nextCursor: string | null): ContentPageResponse {
  return {
    document_id: "doc-1",
    has_more: hasMore,
    language: "es",
    next_cursor: nextCursor,
    node_count: nodes.length,
    nodes: nodes as ContentPageResponse["nodes"],
    schema_version: 1,
    token_count: 0,
    version: 1,
    version_id: "ver-1",
  };
}

describe("collectAllContentNodes", () => {
  it("walks the cursor chain and concatenates every page's nodes", async () => {
    const pages = [
      page([NODE, NODE], true, "c1"),
      page([NODE], true, "c2"),
      page([NODE], false, null),
    ];
    const cursors: (string | undefined)[] = [];
    const nodes = await collectAllContentNodes(async (cursor) => {
      cursors.push(cursor);
      return pages[cursors.length - 1];
    }, "doc-1");
    expect(nodes).toEqual([NODE, NODE, NODE, NODE]);
    // The first call has no cursor; the rest follow the served chain.
    expect(cursors).toEqual([undefined, "c1", "c2"]);
  });

  it("returns a single page's nodes when there is no pagination", async () => {
    const nodes = await collectAllContentNodes(async () => page([NODE], false, null), "doc-1");
    expect(nodes).toEqual([NODE]);
  });

  it("refuses a server that never closes the pagination", async () => {
    await expect(
      collectAllContentNodes(async () => page([NODE], true, "cursor-forever"), "doc-1"),
    ).rejects.toThrow(MaxContentPagesError);
  });
});

describe("buildOfflinePayload", () => {
  it("assembles the validated offline payload from the fetched pieces", () => {
    const payload = buildOfflinePayload({
      documentId: "doc-1",
      title: "Un documento",
      // The content pages carry the language, not the tokens endpoint.
      language: "es",
      nodes: [NODE],
      tokensResponse: {
        document_id: "doc-1",
        token_count: 1,
        tokens: [{ ordinal: 0 }],
        version: 3,
        version_id: "ver-3",
      } as unknown as PlaybackTokensResponse,
    });
    expect(payload.document_id).toBe("doc-1");
    expect(payload.title).toBe("Un documento");
    expect(payload.language).toBe("es");
    expect(payload.version).toBe(3);
    expect(payload.version_id).toBe("ver-3");
    expect(payload.nodes).toEqual([NODE]);
    expect(payload.tokens).toEqual([{ ordinal: 0 }]);
    expect(payload.downloaded_at).toBeTruthy();
  });

  it("keeps an absent content language absent: the payload never invents one", () => {
    const payload = buildOfflinePayload({
      documentId: "doc-1",
      title: "Un documento",
      language: null,
      nodes: [NODE],
      tokensResponse: {
        document_id: "doc-1",
        token_count: 1,
        tokens: [{ ordinal: 0 }],
        version: 3,
        version_id: "ver-3",
      } as unknown as PlaybackTokensResponse,
    });
    expect(payload.language).toBeNull();
  });
});

describe("downloadDocumentForOffline", () => {
  it("propagates an absent content language instead of inventing one", async () => {
    vi.mocked(contentPage).mockResolvedValue({
      document_id: "doc-1",
      has_more: false,
      language: null,
      next_cursor: null,
      node_count: 1,
      nodes: [NODE],
      schema_version: 1,
      token_count: 0,
      version: 1,
      version_id: "ver-1",
    } as unknown as ContentPageResponse);
    vi.mocked(playbackTokens).mockResolvedValue({
      document_id: "doc-1",
      token_count: 1,
      tokens: [{ ordinal: 0 }],
      version: 3,
      version_id: "ver-3",
    } as unknown as PlaybackTokensResponse);
    const saved: OfflinePayload[] = [];
    vi.mocked(saveDownloadedDocument).mockImplementation(async (payload: OfflinePayload) => {
      saved.push(payload);
    });

    await downloadDocumentForOffline("http://api.test", "doc-1", "Un documento");

    expect(saved).toHaveLength(1);
    expect(saved[0].language).toBeNull();
  });

  it("names the walk phase when the content walk fails mid-pagination", async () => {
    // Finding 19 (round 3): a failure mid-cursor-walk is its own phase; the UI must be able to
    // distinguish it from token/store failures instead of showing one generic message.
    vi.mocked(contentPage).mockResolvedValueOnce(page([NODE], true, "cursor-2"));
    vi.mocked(contentPage).mockRejectedValueOnce(new Error("HTTP 500"));
    const error = await downloadDocumentForOffline("http://api.test", "doc-1", "Un documento").then(
      () => null,
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(ContentWalkError);
    expect((error as Error).message).toContain("recorrer el contenido");
  });

  it("lets the already-typed page-cap error pass through unwrapped", async () => {
    let visited = 0;
    vi.mocked(contentPage).mockImplementation(async () => {
      visited += 1;
      return page([NODE], true, `cursor-${visited}`);
    });
    await expect(downloadDocumentForOffline("http://api.test", "doc-1", "Un documento")).rejects.toBeInstanceOf(
      MaxContentPagesError,
    );
  });
});
