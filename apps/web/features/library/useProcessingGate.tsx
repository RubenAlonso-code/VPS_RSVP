/**
 * The processing gate (package F3-06): the document page shows the pipeline state until the
 * canonical version is ready, then hands over to the reader.
 *
 * The upload flow queues ingestion and navigates here immediately; without this gate the reader
 * would fetch content that does not exist yet and show a dead error instead of the promised
 * "processing" state. Polling is every 2s against the authoritative processing row; a failed
 * pipeline shows its honest, bounded error — never a retry loop that hides the failure.
 */

"use client";

import { useCallback, useEffect, useState } from "react";

import { documentProcessing, type DocumentProcessingResponse } from "@/lib/api";

export type GateState =
  | { kind: "polling" }
  | { kind: "ready" }
  | { kind: "failed"; message: string }
  | { kind: "error"; message: string };

const POLL_INTERVAL_MS = 2_000;
const MAX_POLLS = 150; // 5 minutes: the worker is bounded, so is the wait.

export function useProcessingGate(baseUrl: string, documentId: string): GateState {
  const [state, setState] = useState<GateState>({ kind: "polling" });

  const poll = useCallback(async () => {
    try {
      const response = await documentProcessing(baseUrl, documentId);
      setState(gateFor(response));
    } catch (error) {
      // 404 (nothing processed yet) keeps polling; anything else is surfaced honestly.
      setState({ kind: "error", message: error instanceof Error ? error.message : "Error desconocido." });
    }
  }, [baseUrl, documentId]);

  useEffect(() => {
    let polls = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;
    const tick = () => {
      if (cancelled) {
        return;
      }
      polls += 1;
      if (polls > MAX_POLLS) {
        setState({ kind: "error", message: "El procesamiento está tardando demasiado." });
        return;
      }
      void poll().then((/* state updated inside */) => {
        setState((current) => {
          if (current.kind === "polling" && !cancelled) {
            timer = setTimeout(tick, POLL_INTERVAL_MS);
          }
          return current;
        });
      });
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [poll]);

  return state;
}

function gateFor(response: DocumentProcessingResponse): GateState {
  switch (response.status) {
    case "ready":
      return { kind: "ready" };
    case "failed": {
      const detail =
        response.last_error !== null && response.last_error !== undefined && response.last_error !== ""
          ? response.last_error
          : "El procesamiento terminó con un error.";
      return { kind: "failed", message: detail };
    }
    case "pending":
    case "processing":
      return { kind: "polling" };
    default:
      return { kind: "error", message: `Estado de procesamiento desconocido: ${response.status}` };
  }
}

/** The visible half of the gate: what the user sees while the pipeline runs (or dies). */
export function ProcessingGate({ state }: { state: GateState }) {
  if (state.kind === "ready") {
    return null;
  }
  if (state.kind === "failed" || state.kind === "error") {
    return (
      <div role="alert" data-testid="processing-failed">
        <p>No se pudo preparar el documento para lectura.</p>
        <p>{state.message}</p>
      </div>
    );
  }
  return (
    <div role="status" data-testid="processing-status">
      Preparando el documento para lectura…
    </div>
  );
}
