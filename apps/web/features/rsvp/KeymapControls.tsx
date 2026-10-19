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

const ACTION_LABELS: Record<ReaderKeyAction, string> = {
  "toggle-play": "Pausar / Reproducir",
  "seek-forward": "Avanzar",
  "seek-back": "Retroceder",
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
    <section aria-label="Controles de teclado">
      <ul>
        {READER_ACTIONS.map((action) => (
          <li key={action}>
            <span>{ACTION_LABELS[action]}</span>{" "}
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
              {capturing === action ? "Pulsa una tecla…" : "Cambiar"}
            </button>
          </li>
        ))}
      </ul>
      {conflict !== null && (
        <p role="status">
          Esa tecla ya está asignada a «{ACTION_LABELS[conflict]}». Libérala primero.
        </p>
      )}
    </section>
  );
}
