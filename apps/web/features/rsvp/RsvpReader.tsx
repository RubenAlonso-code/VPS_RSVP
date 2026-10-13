/**
 * The fixed-RSVP reader (package F3-03).
 *
 * Fetches the whole token list once (the offline guarantee), builds the deterministic plan with the
 * F3-02 engine, and plays it through the scheduler worker; when workers are unavailable the same
 * scheduler core runs on the main thread as the documented degraded fallback. Pause is immediate,
 * seek is by plan frame, and `prefers-reduced-motion` disables the pivot pulse.
 */

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  buildPlan,
  type TimingPlan,
  type TimingToken,
} from "@rsvp/rsvp-engine";
import { playbackTokens } from "@/lib/api";
import { ReadingEventRecorder } from "@/lib/reading";
import { SchedulerCore } from "@/workers/scheduler-core";

export interface RsvpReaderProps {
  documentId: string;
  /** Initial words per minute; the reader owns the control. */
  initialWpm?: number;
}

type PlaybackState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; plan: TimingPlan };

const MIN_WPM = 100;
const MAX_WPM = 1500;
const WPM_STEP = 50;

/** One interface over both paths: worker postMessage/terminate and the local fallback. */
interface SchedulerTransport {
  post(command: { type: string; plan?: TimingPlan; frameIndex?: number }): void;
  dispose(): void;
}

class WorkerTransport implements SchedulerTransport {
  constructor(private readonly worker: Worker) {}

  post(command: { type: string; plan?: TimingPlan; frameIndex?: number }): void {
    this.worker.postMessage(command);
  }

  dispose(): void {
    this.worker.terminate();
  }
}

/** The main-thread fallback transport: same scheduler core, no worker. */
class LocalTransport implements SchedulerTransport {
  private core: SchedulerCore | null = null;

  constructor(
    private readonly onEvent: (event: { type: "frame" | "paused" | "ended" | "drift"; frameIndex?: number; lagMs?: number }) => void,
  ) {}

  post(command: { type: string; plan?: TimingPlan; frameIndex?: number }): void {
    switch (command.type) {
      case "start":
        this.core?.destroy();
        this.core = new SchedulerCore(command.plan as TimingPlan, {
          onFrame: (frameIndex) => this.onEvent({ type: "frame", frameIndex }),
          onPaused: (frameIndex) => this.onEvent({ type: "paused", frameIndex }),
          onEnded: () => this.onEvent({ type: "ended" }),
          onDrift: (lagMs, frameIndex) => this.onEvent({ type: "drift", lagMs, frameIndex }),
        });
        this.core.start(command.frameIndex ?? 0);
        break;
      case "pause":
        this.core?.pause();
        break;
      case "resume":
        this.core?.resume();
        break;
      case "seek":
        this.core?.seek(command.frameIndex as number);
        break;
      case "destroy":
        this.core?.destroy();
        this.core = null;
        break;
      default:
        break;
    }
  }

  dispose(): void {
    this.core?.destroy();
    this.core = null;
  }
}

export function RsvpReader({ documentId, initialWpm = 300 }: RsvpReaderProps) {
  const [wpm, setWpm] = useState(initialWpm);
  const [playback, setPlayback] = useState<PlaybackState>({ kind: "loading" });
  const [frameIndex, setFrameIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [driftWarning, setDriftWarning] = useState<string | null>(null);
  const transportRef = useRef<SchedulerTransport | null>(null);
  const planRef = useRef<TimingPlan | null>(null);
  const recorderRef = useRef<ReadingEventRecorder | null>(null);
  const reducedMotion = useMemo(
    () =>
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    [],
  );

  const handleEvent = useCallback((event: { type: string; frameIndex?: number; lagMs?: number }) => {
    switch (event.type) {
      case "frame":
        setFrameIndex(event.frameIndex ?? 0);
        break;
      case "paused":
        setPlaying(false);
        break;
      case "ended":
        setPlaying(false);
        break;
      case "drift":
        // Device scheduling failure is telemetry, never reading difficulty: say so once.
        setDriftWarning("Se detectó irregularidad del temporizador de este dispositivo; la lectura no se ve afectada.");
        break;
      default:
        break;
    }
  }, []);

  const spawnTransport = useCallback((): SchedulerTransport => {
    try {
      const worker = new Worker(new URL("../../workers/rsvp-scheduler.worker.ts", import.meta.url));
      worker.onmessage = (event: MessageEvent) => handleEvent(event.data);
      return new WorkerTransport(worker);
    } catch {
      // Degraded fallback: same scheduler core, main thread, jitter-prone but usable.
      return new LocalTransport(handleEvent);
    }
  }, [handleEvent]);

  // Load once, build the plan once; playback is offline from here on.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await playbackTokens("", documentId);
        if (cancelled) {
          return;
        }
        if (response.tokens.length === 0) {
          setPlayback({ kind: "error", message: "El documento no tiene tokens para reproducir." });
          return;
        }
        // Token payloads are open objects on the wire; the canonical model closes them.
        const tokens: TimingToken[] = response.tokens.map((token) => ({
          node_stable_id: token.node_stable_id as string,
          ordinal: token.ordinal as number,
          normalized_text: token.normalized_text as string,
        }));
        const plan = buildPlan(tokens, { wpm, chunk_size: 1, policy: "orp-v1" });
        planRef.current = plan;
        setPlayback({ kind: "ready", plan });
      } catch (error) {
        if (!cancelled) {
          setPlayback({ kind: "error", message: error instanceof Error ? error.message : "Error desconocido." });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // The plan rebuilds only through the explicit WPM control below, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentId]);

  const disposeTransport = useCallback(() => {
    transportRef.current?.dispose();
    transportRef.current = null;
  }, []);

  const send = useCallback((command: { type: string; plan?: TimingPlan; frameIndex?: number }) => {
    if (transportRef.current === null) {
      transportRef.current = spawnTransport();
    }
    transportRef.current?.post(command);
  }, [spawnTransport]);

  useEffect(() => () => disposeTransport(), [disposeTransport]);

  // The recorder exists only while a plan is being played; page hide flushes first (F3-04).
  useEffect(() => {
    if (playback.kind !== "ready") {
      return;
    }
    const recorder = new ReadingEventRecorder({
      documentId,
      sessionId: crypto.randomUUID(),
      deviceId: ensureDeviceId(),
    });
    recorderRef.current = recorder;
    const onHide = () => void recorder.flush();
    document.addEventListener("visibilitychange", onHide);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      recorder.dispose();
      void recorder.flush();
      recorderRef.current = null;
    };
  }, [playback.kind, documentId]);

  const trackEvent = useCallback((type: "playback_started" | "playback_paused" | "playback_ended" | "seek", version?: number) => {
    recorderRef.current?.record(type, undefined, version);
  }, []);

  const start = useCallback(
    (frameIndex = 0) => {
      const plan = planRef.current;
      if (plan === null) {
        return;
      }
      send({ type: "start", plan, frameIndex });
      setPlaying(true);
      trackEvent("playback_started");
    },
    [send, trackEvent],
  );

  const pause = useCallback(() => {
    send({ type: "pause" });
    setPlaying(false);
    trackEvent("playback_paused");
  }, [send, trackEvent]);

  const seek = useCallback(
    (frameIndex: number) => {
      const plan = planRef.current;
      if (plan === null) {
        return;
      }
      const clamped = Math.min(Math.max(frameIndex, 0), plan.frames.length - 1);
      if (playing) {
        send({ type: "seek", frameIndex: clamped });
      } else {
        setFrameIndex(clamped);
      }
      trackEvent("seek");
    },
    [playing, send, trackEvent],
  );

  const changeWpm = useCallback(
    (next: number) => {
      const plan = planRef.current;
      if (plan === null) {
        return;
      }
      const clamped = Math.min(Math.max(next, MIN_WPM), MAX_WPM);
      setWpm(clamped);
      // Rebuild the plan deterministically at the new rate; keep the frame whose FIRST token is
      // the one on screen, so the user's position survives the change.
      const currentToken = plan.frames[Math.min(frameIndex, plan.frames.length - 1)].tokens[0];
      const nextPlan = buildPlan(
        plan.frames.flatMap((frame) => frame.tokens),
        { wpm: clamped, chunk_size: plan.settings.chunk_size, policy: plan.settings.policy },
      );
      const nextIndex = Math.max(
        0,
        nextPlan.frames.findIndex((frame) =>
          frame.tokens.some(
            (token) => token.node_stable_id === currentToken.node_stable_id && token.ordinal === currentToken.ordinal,
          ),
        ),
      );
      planRef.current = nextPlan;
      setFrameIndex(nextIndex);
      if (playing) {
        send({ type: "start", plan: nextPlan, frameIndex: nextIndex });
      }
    },
    [frameIndex, playing, send],
  );

  // Space toggles; arrows seek. Bound on the container so the page never scrolls by accident.
  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key === " ") {
        event.preventDefault();
        if (playing) {
          pause();
        } else {
          start(frameIndex);
        }
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        seek(frameIndex + 10);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        seek(frameIndex - 10);
      }
    },
    [frameIndex, pause, playing, seek, start],
  );

  if (playback.kind === "loading") {
    return <p role="status">Preparando reproducción…</p>;
  }
  if (playback.kind === "error") {
    return (
      <div role="alert">
        <p>No se pudo reproducir el documento.</p>
        <p>{playback.message}</p>
      </div>
    );
  }

  const plan = playback.plan;
  const frame = plan.frames[Math.min(frameIndex, plan.frames.length - 1)];
  const word = frame.tokens.map((token) => token.normalized_text).join(" ");
  const pivotToken = frame.tokens[frame.orp?.token_index ?? 0];
  const pivotText = pivotToken.normalized_text;
  const pivotIndex = frame.orp?.char_index ?? 0;
  const before = pivotText.slice(0, pivotIndex);
  const pivot = [...pivotText].slice(pivotIndex, pivotIndex + 1).join("");
  const after = [...pivotText].slice(pivotIndex + 1).join("");
  const wordDisplay =
    frame.tokens.length === 1 ? (
      <>
        {before}
        <span className={`rsvp-orp${reducedMotion ? " rsvp-orp-still" : ""}`} aria-hidden="true">
          {pivot}
        </span>
        {after}
      </>
    ) : (
      <>{word}</>
    );

  return (
    <div className="rsvp-playback" onKeyDown={onKeyDown} tabIndex={-1} data-testid="rsvp-playback">
      <p className="rsvp-frame" data-testid="rsvp-frame" aria-live="off">
        {wordDisplay}
      </p>
      <p className="rsvp-frame-meta">
        Fotograma {frameIndex + 1} / {plan.frames.length} · {wpm} ppm presentadas ·{" "}
        {plan.rates.effective_wpm} ppm efectivas
      </p>
      {driftWarning !== null ? (
        <p role="status" className="rsvp-drift" data-testid="rsvp-drift">
          {driftWarning}
        </p>
      ) : null}
      <div className="rsvp-controls">
        <button type="button" onClick={() => seek(0)} aria-label="Volver al inicio">
          ⏮
        </button>
        <button type="button" onClick={() => seek(frameIndex - 10)} aria-label="Retroceder 10">
          ◀◀
        </button>
        <button
          type="button"
          onClick={() => (playing ? pause() : start(frameIndex))}
          aria-label={playing ? "Pausar" : "Reproducir"}
          data-testid="rsvp-play-pause"
        >
          {playing ? "⏸" : "▶"}
        </button>
        <button type="button" onClick={() => seek(frameIndex + 10)} aria-label="Avanzar 10">
          ▶▶
        </button>
        <label>
          Velocidad (ppm)
          <input
            type="range"
            min={MIN_WPM}
            max={MAX_WPM}
            step={WPM_STEP}
            value={wpm}
            onChange={(event) => changeWpm(Number(event.target.value))}
            aria-label="Palabras por minuto"
          />
        </label>
      </div>
      <input
        type="range"
        min={0}
        max={plan.frames.length - 1}
        value={frameIndex}
        onChange={(event) => seek(Number(event.target.value))}
        aria-label="Posición en el documento"
        className="rsvp-scrubber"
      />
    </div>
  );
}

/** A stable per-device identifier in localStorage; opaque to the server (F3-04). */
export function ensureDeviceId(): string {
  const key = "rsvp.device_id";
  const existing = localStorage.getItem(key);
  if (existing !== null) {
    return existing;
  }
  const created = crypto.randomUUID();
  localStorage.setItem(key, created);
  return created;
}
