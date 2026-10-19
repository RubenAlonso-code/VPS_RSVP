/**
 * The traditional reader's interaction contracts (package F3-01).
 *
 * jsdom has no layout engine, so IntersectionObserver-driven behaviors are tested through the
 * contracts that do not need geometry: ordered page appending with one in-flight page, the manual
 * fallback button, keyboard focus movement, anchor restoration from `?at=`, and the partial-error
 * state. The observer wiring itself is E2E territory (F3-06).
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ContentPageResponse } from "@/lib/api";
import { TraditionalReader } from "@/features/reader/TraditionalReader";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: pushMock }) }));

const BASE = "http://api.test";

/** Paragraph words are links now (F8-01 D9): block text is read from the block's textContent. */
function blockText(stableId: string): string | null {
  return document.querySelector(`[data-stable-id="${stableId}"]`)?.textContent ?? null;
}

function page(overrides: Partial<ContentPageResponse>, ids: string[]): ContentPageResponse {
  return {
    document_id: "doc-1",
    version_id: "version-1",
    version: 1,
    schema_version: 1,
    language: "es",
    node_count: ids.length,
    token_count: ids.length,
    nodes: ids.map((stable_id, ordinal) => ({
      type: "paragraph",
      stable_id,
      ordinal,
      span: { start: 0, end: 5 },
      original_text: `original ${ordinal}`,
      normalized_text: `párrafo ${stable_id}`,
      language: null,
    })),
    next_cursor: null,
    has_more: false,
    ...overrides,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("TraditionalReader", () => {
  it("Escape returns to RSVP mode preserving the anchor (F8-01 S7)", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(page({}, ["a", "b"])), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);
    await waitFor(() => expect(blockText("a")).toBe("párrafo a"));
    fireEvent.keyDown(screen.getByRole("article"), { key: "Escape" });
    // No observer entries in jsdom: the anchor stays null, so the switch lands at the RSVP top —
    // the same href ModeSwitch renders from the traditional mode.
    expect(pushMock).toHaveBeenCalledWith("/documents/doc-1/rsvp");
  });

  it("loads the first page and renders blocks in document order", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(page({}, ["a", "b"])), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);
    await waitFor(() => expect(blockText("a")).toBe("párrafo a"));
    expect(blockText("b")).toBe("párrafo b");
    expect(screen.getByTestId("reader-end")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("appends the next page through the cursor and stops at the end", async () => {
    const first = page({ next_cursor: "cur2", has_more: true }, ["a"]);
    const second = page({}, ["b", "c"]);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(first), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(second), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);

    const button = await screen.findByRole("button", { name: "Cargar más" });
    await user.click(button);

    await waitFor(() => expect(blockText("c")).toBe("párrafo c"));
    expect(blockText("a")).toBe("párrafo a");
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      `${BASE}/api/v1/documents/doc-1/content?cursor=cur2`,
      expect.anything(),
    );
    expect(screen.getByTestId("reader-end")).toBeInTheDocument();
  });

  it("shows a partial error without losing loaded content", async () => {
    const first = page({ next_cursor: "cur2", has_more: true }, ["a"]);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(first), { status: 200 }))
      .mockRejectedValueOnce(new Error("red caída"));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);

    await user.click(await screen.findByRole("button", { name: "Cargar más" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("red caída");
    expect(blockText("a")).toBe("párrafo a"); // content survives a failed page
  });

  it("moves focus block by block with j/k and never past the ends", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(page({}, ["a", "b", "c"])), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);
    await waitFor(() => expect(blockText("a")).toBe("párrafo a"));
    // Keyboard navigation lives inside the reader: focus a block first, as a reader would.
    (document.querySelector('[data-stable-id="a"]') as HTMLElement).focus();

    await user.keyboard("j"); // from the focused block, j moves to the NEXT one
    expect(document.activeElement).toHaveAttribute("data-stable-id", "b");
    await user.keyboard("j");
    expect(document.activeElement).toHaveAttribute("data-stable-id", "c");
    await user.keyboard("j"); // clamps at the last block
    expect(document.activeElement).toHaveAttribute("data-stable-id", "c");
    expect(document.activeElement).toHaveAttribute("data-stable-id", "c");
    await user.keyboard("k");
    expect(document.activeElement).toHaveAttribute("data-stable-id", "b");
  });

  it("restores the reading position from the initial anchor", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(page({}, ["a", "b", "c"])), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" initialAnchor="b" />);
    await waitFor(() => expect(blockText("b")).toBe("párrafo b"));
    // jsdom cannot compute geometry, but the restore must have queried the anchor and focused it.
    expect(document.activeElement).toHaveAttribute("data-stable-id", "b");
  });

  it("reports a version-pin escape as an error, not silent content swap", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(page({ next_cursor: "cur2", has_more: true }, ["a"])), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify(page({ version_id: "version-2" }, ["b"])), { status: 200 }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<TraditionalReader baseUrl={BASE} documentId="doc-1" />);
    await user.click(await screen.findByRole("button", { name: "Cargar más" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("versión del documento cambió");
    expect(blockText("b")).toBeNull();
  });
});
