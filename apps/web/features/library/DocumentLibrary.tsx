/**
 * The document library (package F3-01): find, open, and see the state of your documents.
 *
 * One client component, three states — loading, error (with retry), empty — plus the list itself.
 * Every row links into the traditional reader; the pipeline state is the same vocabulary the
 * processing endpoint serves.
 *
 * F6-01 (ADR 0034 D3/D4/D7): each ready document carries an explicit offline state and a
 * download action. Downloads run through the offline store (quota-guarded, atomic); a refusal is
 * a visible typed error, never a silent failure.
 */

"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

import { listDocuments, type DocumentSummary } from "@/lib/api";
import { ContentWalkError, downloadDocumentForOffline } from "@/lib/offline-download";
import { QuotaExceededError, deleteDownloadedDocument, listDownloadedIds } from "@/lib/offline-store";

export interface DocumentLibraryProps {
  /** The public API base (`API_BASE_URL`). */
  baseUrl: string;
}

type LibraryState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; documents: DocumentSummary[] };

const STATUS_LABELS: Record<string, string> = {
  pending: "En cola",
  processing: "Procesando",
  ready: "Listo",
  failed: "Error",
};

export function DocumentLibrary({ baseUrl }: DocumentLibraryProps) {
  const [state, setState] = useState<LibraryState>({ kind: "loading" });
  const [downloadedIds, setDownloadedIds] = useState<Set<string>>(new Set());
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const response = await listDocuments(baseUrl);
      setState({ kind: "ready", documents: response.documents });
    } catch (error) {
      setState({
        kind: "error",
        message: error instanceof Error ? error.message : "Error desconocido.",
      });
    }
  }, [baseUrl]);

  const refreshOfflineIds = useCallback(async () => {
    setDownloadedIds(new Set(await listDownloadedIds()));
  }, []);

  const [removeError, setRemoveError] = useState<string | null>(null);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    void refreshOfflineIds();
  }, [refreshOfflineIds]);

  const handleDownload = useCallback(
    async (document: DocumentSummary) => {
      setDownloadingId(document.document_id);
      setDownloadError(null);
      try {
        await downloadDocumentForOffline(baseUrl, document.document_id, document.title);
        await refreshOfflineIds();
      } catch (error) {
        setDownloadError(
          error instanceof QuotaExceededError
            ? error.message
            : error instanceof ContentWalkError
              ? error.message // the walk phase names its cause (round-3 finding 19)
              : "No se pudo descargar el documento para lectura sin conexión.",
        );
      } finally {
        setDownloadingId(null);
      }
    },
    [baseUrl, refreshOfflineIds],
  );

  const handleRemove = useCallback(
    async (documentId: string) => {
      setRemoveError(null);
      try {
        await deleteDownloadedDocument(documentId);
        await refreshOfflineIds();
      } catch (error) {
        // A failed removal must reach the user (cleanup round 3, P1 item 2): the offline mark
        // stays for a copy that is still there, and the reason is shown instead of swallowed.
        setRemoveError(error instanceof Error ? error.message : "No se pudo quitar la descarga.");
      }
    },
    [refreshOfflineIds],
  );

  if (state.kind === "loading") {
    return <p role="status">Cargando biblioteca…</p>;
  }
  if (state.kind === "error") {
    return (
      <div role="alert">
        <p>No se pudo cargar la biblioteca.</p>
        <p>{state.message}</p>
        <button type="button" onClick={() => void refresh()}>
          Reintentar
        </button>
      </div>
    );
  }
  if (state.documents.length === 0) {
    return (
      <div data-testid="library-empty">
        <p>Tu biblioteca está vacía.</p>
        <p>Sube un documento para empezar a leerlo.</p>
      </div>
    );
  }
  return (
    <div>
      {downloadError !== null && (
        <div role="alert" data-testid="download-error">
          <p>{downloadError}</p>
        </div>
      )}
      {removeError !== null && (
        <div role="alert" data-testid="remove-error">
          <p>{removeError}</p>
        </div>
      )}
      <ul className="rsvp-library" aria-label="Documentos">
        {state.documents.map((document) => {
          const downloaded = downloadedIds.has(document.document_id);
          const isReady = document.processing_status === "ready";
          return (
            <li
              key={document.document_id}
              className="rsvp-library-row"
              data-testid={`document-row-${document.document_id}`}
            >
              <Link href={`/documents/${document.document_id}`} className="rsvp-library-link">
                <span className="rsvp-library-title">{document.title}</span>
                <span className={`rsvp-library-status rsvp-status-${document.processing_status ?? "none"}`}>
                  {document.processing_status === null
                    ? "Sin procesar"
                    : (STATUS_LABELS[document.processing_status] ?? document.processing_status)}
                </span>
                <time dateTime={new Date(document.created_at).toISOString()}>
                  {new Date(document.created_at).toLocaleDateString("es")}
                </time>
              </Link>
              {isReady && (
                <div className="rsvp-library-offline" data-testid={`offline-state-${document.document_id}`}>
                  <span className="rsvp-offline-mark">{downloaded ? "Disponible offline" : "No descargada"}</span>
                  {downloaded ? (
                    <button type="button" onClick={() => void handleRemove(document.document_id)}>
                      Quitar descarga
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={downloadingId !== null}
                      onClick={() => void handleDownload(document)}
                    >
                      {downloadingId === document.document_id ? "Descargando…" : "Descargar para offline"}
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
