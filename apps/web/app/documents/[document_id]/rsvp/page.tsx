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

function ReaderBody({ documentId }: { documentId: string }) {
  const search = useSearchParams();
  const anchor = search.get("at");
  const version = search.get("v");
  return (
    <RsvpReader
      documentId={documentId}
      initialNodeAnchor={anchor}
      anchorVersion={version === null ? null : Number(version)}
    />
  );
}
