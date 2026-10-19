/**
 * The library page (package F3-01): the product's home is the user's document list.
 *
 * The API base is empty on purpose: the browser calls the API same-origin through the Next.js
 * rewrite proxy (`next.config.mjs`), which keeps the session cookie first-party. Strings come
 * from the i18n catalog (F6-04, ADR 0037); the UI locale never touches document metadata (S2).
 */

"use client";

import { DocumentLibrary } from "@/features/library/DocumentLibrary";
import { LocaleSelector } from "@/features/library/LocaleSelector";
import { LogoutButton } from "@/features/library/LogoutButton";
import { SyncStatus } from "@/features/library/SyncStatus";
import { UploadForm } from "@/features/library/UploadForm";
import { t } from "@/lib/i18n-core";
import { API_BASE_URL } from "@/lib/config";
import { useSyncLoop } from "@/lib/use-sync-loop";
import { useUiLocale } from "@/lib/ui-locale";

export default function LibraryPage() {
  const sync = useSyncLoop();
  const { locale } = useUiLocale();
  return (
    <main className="rsvp-page">
      <header className="rsvp-page-header">
        <h1>{t(locale, "nav.library")}</h1>
        <nav aria-label={t(locale, "nav.account")}>
          <a href="/login">{t(locale, "nav.login")}</a>
          {/* F6-01 (ADR 0034 D6): the exit wipes the offline store and the SW caches before the
              idempotent logout API call — local downloads never outlive the session. */}
          <LogoutButton />
          {/* F6-02 (ADR 0035 D6): sync state is visible — pending, syncing, and failed
              mutations with explicit discard, never a silent drop. */}
          <SyncStatus pending={sync.pending} syncing={sync.syncing} failures={sync.failures} onDiscard={sync.discard} />
          {/* F6-04 (ADR 0037): the UI locale switch — es, en, and the RTL pseudo-locale. */}
          <LocaleSelector />
        </nav>
      </header>
      <DocumentLibrary baseUrl={API_BASE_URL} />
      <section aria-label={t(locale, "upload.sectionAria")} className="rsvp-upload-section">
        <h2>{t(locale, "upload.title")}</h2>
        <UploadForm />
      </section>
    </main>
  );
}
