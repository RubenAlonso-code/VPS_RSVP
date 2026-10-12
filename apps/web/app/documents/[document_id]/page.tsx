/**
 * The traditional reader page (package F3-01).
 *
 * `?at=<stable_id>` restores a reading position (the F3-05 contract input). Server components
 * cannot read search params into a client prop without `useSearchParams`, so the page reads it
 * client-side and hands the anchor to the reader.
 */

"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { TraditionalReader } from "@/features/reader/TraditionalReader";
import { API_BASE_URL } from "@/lib/config";

function ReaderPage() {
  const searchParams = useSearchParams();
  const documentId = useDocumentId();
  const at = searchParams.get("at");
  if (documentId === null) {
    return <p role="alert">Falta el identificador del documento.</p>;
  }
  return (
    <main className="rsvp-page rsvp-page-reader">
      <nav aria-label="Biblioteca" className="rsvp-reader-nav">
        <Link href="/">&#8592; Biblioteca</Link>
        {at !== null ? (
          <Link href={`/documents/${documentId}?at=${encodeURIComponent(at)}`} data-testid="position-link">
            Copiar posición
          </Link>
        ) : null}
      </nav>
      <TraditionalReader baseUrl={API_BASE_URL} documentId={documentId} initialAnchor={at} />
    </main>
  );
}

import { useParams } from "next/navigation";

function useDocumentId(): string | null {
  const params = useParams<{ document_id?: string }>();
  const value = params?.document_id;
  return typeof value === "string" ? value : null;
}

export default function ReaderRoute() {
  return (
    <Suspense fallback={<p role="status">Cargando…</p>}>
      <ReaderPage />
    </Suspense>
  );
}
