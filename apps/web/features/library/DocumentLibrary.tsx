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
import { isUnauthenticated, redirectToLogin } from "@/lib/auth-redirect";
import { ContentWalkError, downloadDocumentForOffline } from "@/lib/offline-download";
import { QuotaExceededError, deleteDownloadedDocument, listDownloadedIds } from "@/lib/offline-store";
import { t, type MessageKey, type UiLocale } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

export interface DocumentLibraryProps {
  /** The public API base (`API_BASE_URL`). */
  baseUrl: string;
}

type LibraryState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; documents: DocumentSummary[] };

const STATUS_KEYS: Record<string, MessageKey> = {
  pending: "library.statusPending",
  processing: "library.statusProcessing",
  ready: "library.statusReady",
  failed: "library.statusFailed",
};

export function DocumentLibrary({ baseUrl }: DocumentLibraryProps) {
  const { locale } = useUiLocale();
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
      // CHECK 1.7: an expired/absent session is a redirect, not a raw error with an upload form.
      if (isUnauthenticated(error)) {
        redirectToLogin();
        return;
      }
      setState({
        kind: "error",
        message: error instanceof Error ? error.message : t(locale, "library.unknownError"),
      });
    }
  }, [baseUrl, locale]);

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
              : t(locale, "library.downloadError"),
        );
      } finally {
        setDownloadingId(null);
      }
    },
    [baseUrl, locale, refreshOfflineIds],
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
        setRemoveError(error instanceof Error ? error.message : t(locale, "library.removeError"));
      }
    },
    [locale, refreshOfflineIds],
  );

  if (state.kind === "loading") {
    return <p role="status">{t(locale, "library.loading")}</p>;
  }
  if (state.kind === "error") {
    return (
      <div role="alert">
        <p>{t(locale, "library.loadError")}</p>
        <p>{state.message}</p>
        <button type="button" onClick={() => void refresh()}>
          {t(locale, "library.retry")}
        </button>
      </div>
    );
  }
  if (state.documents.length === 0) {
    return (
      <div data-testid="library-empty">
        <p>{t(locale, "library.empty")}</p>
        <p>{t(locale, "library.emptyHint")}</p>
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
      <ul className="rsvp-library" aria-label={t(locale, "library.documentsAria")}>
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
                    ? t(locale, "library.statusNone")
                    : (STATUS_KEYS[document.processing_status]
                      ? t(locale, STATUS_KEYS[document.processing_status])
                      : document.processing_status)}
                </span>
                <time dateTime={new Date(document.created_at).toISOString()}>
                  {new Intl.DateTimeFormat(locale).format(new Date(document.created_at))}
                </time>
              </Link>
              {isReady && (
                <div className="rsvp-library-offline" data-testid={`offline-state-${document.document_id}`}>
                  <span className="rsvp-offline-mark">{downloaded ? t(locale, "library.offlineAvailable") : t(locale, "library.offlineNotDownloaded")}</span>
                  {downloaded ? (
                    <button type="button" onClick={() => void handleRemove(document.document_id)}>
                      {t(locale, "library.removeDownload")}
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={downloadingId !== null}
                      onClick={() => void handleDownload(document)}
                    >
                      {downloadingId === document.document_id ? t(locale, "library.downloading") : t(locale, "library.downloadForOffline")}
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
