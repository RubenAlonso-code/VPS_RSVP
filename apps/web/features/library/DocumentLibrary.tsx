/**
 * The document library (package F3-01): find, open, and see the state of your documents.
 *
 * One client component, three states — loading, error (with retry), empty — plus the list itself.
 * Every row links into the traditional reader; the pipeline state is the same vocabulary the
 * processing endpoint serves.
 */

"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

import { listDocuments, type DocumentSummary } from "@/lib/api";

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

  useEffect(() => {
    void refresh();
  }, [refresh]);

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
    <ul className="rsvp-library" aria-label="Documentos">
      {state.documents.map((document) => (
        <li key={document.document_id} className="rsvp-library-row" data-testid={`document-row-${document.document_id}`}>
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
        </li>
      ))}
    </ul>
  );
}
