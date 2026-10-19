"use client";

/**
 * The sync state surface (F6-02, ADR 0035 D6, S4): pending mutations show their count, a
 * running drain says so, and a failed mutation stays visible with its reason until the user
 * explicitly discards it. Nothing is ever silently dropped. The live state that feeds this
 * component comes from the sync wiring (T6); the component stays presentational.
 */

import { t } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

export interface SyncFailure {
  client_mutation_id: string;
  reason: string;
}

export interface SyncStatusProps {
  pending: number;
  syncing: boolean;
  failures: SyncFailure[];
  onDiscard: (clientMutationId: string) => void;
}

export function SyncStatus({ pending, syncing, failures, onDiscard }: SyncStatusProps) {
  const { locale } = useUiLocale();
  if (pending === 0 && failures.length === 0 && !syncing) {
    return null;
  }
  return (
    <div data-testid="sync-status">
      {syncing ? (
        <p role="status">{t(locale, "sync.syncing")}</p>
      ) : (
        pending > 0 && (
          <p role="status">
            {t(locale, pending === 1 ? "sync.pendingOne" : "sync.pendingMany", { count: pending })}
          </p>
        )
      )}
      {failures.map((failure) => (
        <div key={failure.client_mutation_id} role="alert">
          <p>{t(locale, "sync.failedPrefix", { reason: failure.reason })}</p>
          <button type="button" onClick={() => onDiscard(failure.client_mutation_id)}>
            {t(locale, "sync.discard")}
          </button>
        </div>
      ))}
    </div>
  );
}
