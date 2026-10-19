/**
 * The reader key rebinding control (F6-03, ADR 0036 D2, S1).
 *
 * One row per action: its label, its current binding, and a capture button. A pressed key goes
 * through the onRebind callback; a taken key rejects with the conflicting action's name — the
 * component surfaces that and never applies the rebind. Escape cancels the capture.
 */
import { useState, type KeyboardEvent } from "react";

import {
  READER_ACTIONS,
  type ReaderKeyAction,
  type ReaderKeymap,
  type RebindResult,
} from "@/lib/reader-keys";
import { t, type MessageKey } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

const ACTION_LABEL_KEYS: Record<ReaderKeyAction, MessageKey> = {
  "toggle-play": "keys.togglePlay",
  "seek-forward": "keys.seekForward",
  "seek-back": "keys.seekBack",
  "speed-up": "keys.speedUp",
  "speed-down": "keys.speedDown",
  "open-traditional": "keys.openTraditional",
};

function displayKey(key: string): string {
  return key === " " ? "Espacio" : key;
}

export function KeymapControls({
  keymap,
  onRebind,
}: {
  keymap: ReaderKeymap;
  onRebind: (action: ReaderKeyAction, key: string) => RebindResult;
}) {
  const [capturing, setCapturing] = useState<ReaderKeyAction | null>(null);
  const [conflict, setConflict] = useState<ReaderKeyAction | null>(null);
  const { locale } = useUiLocale();

  const handleKeyDown = (event: KeyboardEvent, action: ReaderKeyAction) => {
    if (event.key === "Escape") {
      setCapturing(null);
      return;
    }
    event.preventDefault();
    const result = onRebind(action, event.key);
    setConflict(result.ok ? null : result.conflict);
    setCapturing(null);
  };

  return (
    <section aria-label={t(locale, "keys.title")}>
      <ul>
        {READER_ACTIONS.map((action) => (
          <li key={action}>
            <span>{t(locale, ACTION_LABEL_KEYS[action])}</span>{" "}
            <kbd data-testid={`key-binding-${action}`}>{displayKey(keymap[action])}</kbd>{" "}
            <button
              type="button"
              data-testid={`key-change-${action}`}
              onKeyDown={(event) => {
                if (capturing === action) {
                  handleKeyDown(event, action);
                }
              }}
              onClick={() => {
                setConflict(null);
                setCapturing(capturing === action ? null : action);
              }}
            >
              {capturing === action ? t(locale, "keys.capturing") : t(locale, "keys.change")}
            </button>
          </li>
        ))}
      </ul>
      {conflict !== null && (
        <p role="status">{t(locale, "keys.conflict", { action: t(locale, ACTION_LABEL_KEYS[conflict]) })}</p>
      )}
    </section>
  );
}
