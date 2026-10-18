/**
 * The library page (package F3-01): the product's home is the user's document list.
 *
 * The API base is empty on purpose: the browser calls the API same-origin through the Next.js
 * rewrite proxy (`next.config.mjs`), which keeps the session cookie first-party.
 */

"use client";

import { DocumentLibrary } from "@/features/library/DocumentLibrary";
import { LogoutButton } from "@/features/library/LogoutButton";
import { UploadForm } from "@/features/library/UploadForm";
import { API_BASE_URL } from "@/lib/config";

export default function LibraryPage() {
  return (
    <main className="rsvp-page">
      <header className="rsvp-page-header">
        <h1>Biblioteca</h1>
        <nav aria-label="Cuenta">
          <a href="/login">Entrar</a>
          {/* F6-01 (ADR 0034 D6): the exit wipes the offline store and the SW caches before the
              idempotent logout API call — local downloads never outlive the session. */}
          <LogoutButton />
        </nav>
      </header>
      <DocumentLibrary baseUrl={API_BASE_URL} />
      <section aria-label="Subir documento" className="rsvp-upload-section">
        <h2>Subir un documento</h2>
        <UploadForm />
      </section>
    </main>
  );
}
