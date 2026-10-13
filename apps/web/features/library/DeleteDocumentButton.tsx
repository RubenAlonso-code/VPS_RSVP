/**
 * The delete control (package F3-06): the deletion journey's last step, on the document page.
 *
 * The API contract is `DELETE /api/v1/documents/{id}` (202 + async sweep), so the UI confirms
 * first, requests the deletion, and returns to the library; the tombstone state is server-owned
 * and the library simply stops listing the document.
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { csrfWriteHeaders } from "@/lib/config";

export function DeleteDocumentButton({ documentId }: { documentId: string }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const router = useRouter();

  const requestDeletion = async () => {
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`/api/v1/documents/${encodeURIComponent(documentId)}`, {
        method: "DELETE",
        credentials: "include",
        headers: csrfWriteHeaders(),
      });
      if (!response.ok && response.status !== 404) {
        throw new Error(`Error ${response.status}`);
      }
      router.push("/");
      router.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Error desconocido.");
      setBusy(false);
    }
  };

  if (error !== null) {
    return (
      <div role="alert" className="rsvp-delete-error">
        <p>No se pudo eliminar el documento: {error}</p>
        <button type="button" onClick={() => setConfirming(false)}>
          Cerrar
        </button>
      </div>
    );
  }

  if (!confirming) {
    return (
      <button
        type="button"
        className="rsvp-delete-button"
        data-testid="delete-document"
        aria-label="Eliminar documento"
        onClick={() => setConfirming(true)}
      >
        Eliminar
      </button>
    );
  }

  return (
    <span className="rsvp-delete-confirm" data-testid="delete-confirm" role="group" aria-label="Confirmar eliminación">
      <span>¿Eliminar este documento y todo su contenido?</span>
      <button type="button" data-testid="delete-confirm-yes" disabled={busy} onClick={() => void requestDeletion()}>
        {busy ? "Eliminando…" : "Sí, eliminar"}
      </button>
      <button type="button" onClick={() => setConfirming(false)}>
        Cancelar
      </button>
    </span>
  );
}
