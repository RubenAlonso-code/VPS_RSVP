"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { RsvpReader } from "@/features/rsvp/RsvpReader";

/** The fixed-RSVP playback route (F3-03), with mode-sync anchors from F3-05 (`?at=`, `?v=`). */
export default function RsvpPlaybackPage({ params }: { params: Promise<{ document_id: string }> }) {
  return (
    <main className="rsvp-main">
      <h1>Lectura RSVP</h1>
      <p>
        <Link href="/documents">Volver a la biblioteca</Link>
      </p>
      <Suspense fallback={<p role="status">Cargando…</p>}>
        <ReaderWithParams params={params} />
      </Suspense>
    </main>
  );
}

async function ReaderWithParams({ params }: { params: Promise<{ document_id: string }> }) {
  const { document_id } = await params;
  return <ReaderBody documentId={document_id} />;
}

function parseVersionParam(raw: string | null): number | null {
  // A malformed `?v=` is an honest mismatch (the anchor is ignored), never NaN arithmetic:
  // only a safe positive integer pins a version (review advisory malformed-version-param).
  if (raw === null) {
    return null;
  }
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

function parseOrdinalParam(raw: string | null): number | null {
  // A malformed `?o=` degrades to the node anchor (F8-01 D9): only a safe non-negative
  // integer refines the anchor to one token.
  if (raw === null) {
    return null;
  }
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : null;
}

function ReaderBody({ documentId }: { documentId: string }) {
  const search = useSearchParams();
  return (
    <RsvpReader
      documentId={documentId}
      initialNodeAnchor={search.get("at")}
      anchorVersion={parseVersionParam(search.get("v"))}
      initialTokenOrdinal={parseOrdinalParam(search.get("o"))}
    />
  );
}
