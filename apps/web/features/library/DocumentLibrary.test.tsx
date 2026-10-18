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
vi.mock("@/lib/offline-download", () => ({
  downloadDocumentForOffline: vi.fn(async () => {}),
}));

import { DocumentLibrary } from "@/features/library/DocumentLibrary";
import { deleteDownloadedDocument } from "@/lib/offline-store";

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
