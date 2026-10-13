import { Suspense } from "react";
import Link from "next/link";

import { RsvpReader } from "@/features/rsvp/RsvpReader";

/** The fixed-RSVP playback route (package F3-03): the traditional reader stays at its own URL. */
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
  return <RsvpReader documentId={document_id} />;
}
