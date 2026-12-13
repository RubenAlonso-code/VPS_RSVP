/**
 * The upload form (package F3-06): the browser path of the VS1 journey — TXT in, processing queued.
 *
 * The storage network is private, so the browser cannot PUT parts directly: the API relays each
 * part (`PUT /documents/{id}/uploads/{uid}/parts/{n}`, the F3-06 server-proxied path) and the
 * browser reports the returned ETags at completion. Small VS1 documents fit one part; the loop
 * handles as many as the server's declared part list implies.
 */

"use client";

import { useRef, useState } from "react";

import { useRouter } from "next/navigation";

import { csrfWriteHeaders } from "@/lib/config";

import { t } from "@/lib/i18n-core";
import { declaredContentType, UPLOAD_ACCEPT } from "@/lib/upload-types";
import { useUiLocale } from "@/lib/ui-locale";

type UploadPhase =
  | { kind: "idle" }
  | { kind: "working"; message: string }
  | { kind: "error"; message: string };

async function requestJson(path: string, method: string, body?: unknown): Promise<unknown> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? csrfWriteHeaders() : csrfWriteHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let message = `Error ${response.status}`;
    try {
      const payload = (await response.json()) as { error?: { message?: string } };
      message = payload.error?.message ?? message;
    } catch {
      // a body that does not parse is a transport failure; the status still reports
    }
    throw new Error(message);
  }
  return response.json();
}

export function UploadForm() {
  const [phase, setPhase] = useState<UploadPhase>({ kind: "idle" });
  const { locale } = useUiLocale();
  const fileRef = useRef<HTMLInputElement | null>(null);
  const router = useRouter();

  const upload = async (file: File) => {
    // One upload at a time: a second selection while working would overlap a live upload
    // (re-derived F3-06 advisory, R3-006/R3-007).
    if (phase.kind === "working") {
      return;
    }
    setPhase({ kind: "working", message: t(locale, "upload.creating") });
    try {
      const created = (await requestJson("/api/v1/documents", "POST", {
        title: file.name.replace(/\.[^.]+$/, ""),
      })) as { document_id: string };
      const documentId = created.document_id;

      setPhase({ kind: "working", message: t(locale, "upload.starting") });
      const started = (await requestJson(`/api/v1/documents/${documentId}/uploads`, "POST", {
        content_type: declaredContentType(file),
        expected_size_bytes: file.size,
      })) as { upload_id: string; part_size_bytes: number; parts: Array<{ url: string; part_number: number }> };
      if (typeof started.part_size_bytes !== "number" || started.part_size_bytes < 1) {
        throw new Error("La respuesta del servidor no declara un tamaño de parte válido.");
      }

      // The slice size is the server-declared part size, not a client-side recomputation: the
      // server owns the part geometry (review advisory R3-004, package F3-06).
      const partSize = started.part_size_bytes;
      // The part count is the server's declared list length; with the declared part size, the
      // loop covers every byte exactly once.
      const partCount = Math.max(1, started.parts.length);
      const bytes = await file.arrayBuffer();
      setPhase({ kind: "working", message: t(locale, "upload.uploadingParts") });
      const etags: Array<{ part_number: number; etag: string }> = [];
      for (let partNumber = 1; partNumber <= partCount; partNumber += 1) {
        const slice = bytes.slice((partNumber - 1) * partSize, partNumber * partSize);
        const response = await fetch(
          `/api/v1/documents/${documentId}/uploads/${started.upload_id}/parts/${partNumber}`,
          {
            method: "PUT",
            credentials: "include",
            headers: csrfWriteHeaders({ "Content-Type": "application/octet-stream" }),
            body: slice,
          },
        );
        if (!response.ok) {
          throw new Error(`Error ${response.status} subiendo la parte ${partNumber}`);
        }
        const stored = (await response.json()) as { etag?: unknown };
        // Completion reports only ETags the server actually returned; an empty or missing one is
        // an error, never a forged value (review advisory R3-005, package F3-06).
        if (typeof stored.etag !== "string" || stored.etag === "") {
          throw new Error(`La respuesta de la parte ${partNumber} no trajo un ETag válido.`);
        }
        etags.push({ part_number: partNumber, etag: stored.etag });
      }

      setPhase({ kind: "working", message: t(locale, "upload.completing") });
      await requestJson(`/api/v1/uploads/${started.upload_id}/complete`, "POST", {
        parts: etags,
      });

      setPhase({ kind: "working", message: t(locale, "upload.queuing") });
      await requestJson(`/api/v1/documents/${documentId}/ingestion`, "POST", {});
      router.push(`/documents/${documentId}`);
    } catch (error) {
      setPhase({ kind: "error", message: error instanceof Error ? error.message : t(locale, "library.unknownError") });
    }
  };

  return (
    <div className="rsvp-upload" data-testid="upload-form">
      <input
        ref={fileRef}
        type="file"
        accept={UPLOAD_ACCEPT}
        aria-label={t(locale, "upload.fileAria")}
        disabled={phase.kind === "working"}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file !== undefined) {
            void upload(file);
          }
        }}
      />
      {phase.kind === "working" ? (
        <p role="status" data-testid="upload-status">
          {phase.message}
        </p>
      ) : null}
      {phase.kind === "error" ? (
        <div role="alert">
          <p>{t(locale, "upload.uploadError")}</p>
          <p>{phase.message}</p>
        </div>
      ) : null}
    </div>
  );
}
