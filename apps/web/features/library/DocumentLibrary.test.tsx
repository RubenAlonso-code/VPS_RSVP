/**
 * The library component's states (package F3-01): loading, error-with-retry, empty, and the list
 * itself with pipeline-state labels and links into the reader.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/offline-store", () => {
  class QuotaExceededError extends Error {}
  return {
    QuotaExceededError,
    listDownloadedIds: vi.fn(async () => new Set(["doc-1"])),
    deleteDownloadedDocument: vi.fn(async () => {}),
    wipeOfflineStore: vi.fn(async () => {}),
    wipeServiceWorkerCaches: vi.fn(async () => {}),
  };
});
vi.mock("@/lib/offline-download", () => {
  // Same shape and message format as the real class, so the UI test can assert on the message
  // DocumentLibrary surfaces for it.
  class ContentWalkError extends Error {
    constructor(documentId: string, original: unknown) {
      const detail = original instanceof Error ? original.message : String(original);
      super(`la descarga falló al recorrer el contenido del documento ${documentId} (${detail})`);
      this.name = "ContentWalkError";
    }
  }
  return {
    ContentWalkError,
    downloadDocumentForOffline: vi.fn(async () => {}),
  };
});

import { DocumentLibrary } from "@/features/library/DocumentLibrary";
import { ContentWalkError, downloadDocumentForOffline } from "@/lib/offline-download";
import { deleteDownloadedDocument, listDownloadedIds } from "@/lib/offline-store";

const BASE = "http://api.test";

const LIBRARY = {
  documents: [
    {
      document_id: "doc-1",
      title: "Informe <Anual>",
      created_at: "2026-10-11T12:00:00Z",
      processing_status: "ready",
    },
    {
      document_id: "doc-2",
      title: "Borrador",
      created_at: "2026-10-10T12:00:00Z",
      processing_status: null,
    },
  ],
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(deleteDownloadedDocument).mockClear();
});

describe("DocumentLibrary", () => {
  it("surfaces a failed removal instead of swallowing it, and the mark does not lie", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(LIBRARY), { status: 200 })));
    vi.mocked(deleteDownloadedDocument).mockRejectedValueOnce(new Error("no se pudo borrar"));
    const user = userEvent.setup();
    render(<DocumentLibrary baseUrl={BASE} />);

    expect(await screen.findByText("Informe <Anual>")).toBeInTheDocument();
    expect(screen.getByText("Disponible offline")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Quitar descarga" }));
    expect(await screen.findByTestId("remove-error")).toHaveTextContent("no se pudo borrar");
    expect(screen.getByText("Disponible offline")).toBeInTheDocument();
  });

  it("names the walk phase when the content walk fails mid-download", async () => {
    // Finding 19 (round 3): the walk failure carries its own message; the library surfaces it
    // instead of the generic download failure (the core test pins the real class's message).
    vi.mocked(downloadDocumentForOffline).mockRejectedValueOnce(
      new ContentWalkError("doc-1", new Error("HTTP 500")),
    );
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(LIBRARY), { status: 200 })));
    vi.mocked(listDownloadedIds).mockResolvedValueOnce([]); // doc-1 offers the download button
    const user = userEvent.setup();
    render(<DocumentLibrary baseUrl={BASE} />);
    const button = await screen.findByRole("button", { name: "Descargar para offline" });
    await user.click(button);
    expect(await screen.findByTestId("download-error")).toHaveTextContent("recorrer el contenido");
  });

  it("renders every row newest first as the API ordered it, with links into the reader", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(LIBRARY), { status: 200 })));
    render(<DocumentLibrary baseUrl={BASE} />);
    expect(await screen.findByText("Informe <Anual>")).toBeInTheDocument();
    expect(screen.getByText("Borrador")).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: /Informe|Borrador/ });
    expect(links[0]).toHaveAttribute("href", "/documents/doc-1");
    expect(links[1]).toHaveAttribute("href", "/documents/doc-2");
    expect(screen.getByText("Listo")).toBeInTheDocument();
    expect(screen.getByText("Sin procesar")).toBeInTheDocument();
  });

  it("starts in the loading state, so the list never flashes empty", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(<DocumentLibrary baseUrl={BASE} />);
    expect(screen.getByRole("status")).toHaveTextContent("Cargando biblioteca");
  });

  it("shows failures with a retry that refetches", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("red caída"))
      .mockResolvedValueOnce(new Response(JSON.stringify(LIBRARY), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<DocumentLibrary baseUrl={BASE} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("red caída");
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Informe <Anual>")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("shows an explicit empty state, never a blank list", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ documents: [] }), { status: 200 })));
    render(<DocumentLibrary baseUrl={BASE} />);
    expect(await screen.findByTestId("library-empty")).toBeInTheDocument();
  });
});
