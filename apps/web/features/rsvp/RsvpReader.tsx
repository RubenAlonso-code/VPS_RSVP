/**
 * The fixed-RSVP reader (package F3-03).
 *
 * Fetches the whole token list once (the offline guarantee), builds the deterministic plan with the
 * F3-02 engine, and plays it through the scheduler worker; when workers are unavailable the same
 * scheduler core runs on the main thread as the documented degraded fallback. Pause is immediate,
 * seek is by plan frame, and `prefers-reduced-motion` disables the pivot pulse.
 */

"use client";

import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";

import {
  buildPlan,
  frameIndexForToken,
  POLICY_VERSION,
  supportLevel,
  type TimingPlan,
  type TimingToken,
} from "@rsvp/rsvp-engine";
import { contentPage, playbackTokens } from "@/lib/api";
import { isUnauthenticated, redirectToLogin } from "@/lib/auth-redirect";
import { classifyLoadFailure } from "@/lib/load-failure";
import {
  actionForKey,
  loadKeymap,
  rebindKeymap,
  saveKeymap,
  type ReaderKeyAction,
  type ReaderKeymap,
} from "@/lib/reader-keys";
import { KeymapControls } from "./KeymapControls";
import {
  loadContrast,
  loadFontScale,
  saveContrast,
  saveFontScale,
  type FontScale,
} from "@/lib/reader-prefs";
import { ReadingPreferences } from "@/features/reader/ReadingPreferences";
import { ThemeToggle } from "@/features/reader/ThemeToggle";
import { t, type MessageKey } from "@/lib/i18n-core";
import { isRtlLanguage } from "@/lib/reading-direction";
import { currentSentenceRange, nextSentenceFrame, previousSentenceFrame } from "@/lib/sentences";
import { chapterMap, type ChapterMap } from "@/lib/chapters";
import { measuredWpm, remainingMs } from "@/lib/progress";
import { useUiLocale } from "@/lib/ui-locale";
import { useRouter } from "next/navigation";
import { ReadingEventRecorder } from "@/lib/reading";
import { ModeSwitch } from "@/features/reading/ModeSwitch";
import { frameToNodeAnchor, nodeToFrameIndex, otherModeHref } from "@/features/reading/mode-sync";
import { csrfWriteHeaders } from "@/lib/config";
import { ensureDeviceId } from "@/lib/device";
import { getDownloadedDocument } from "@/lib/offline-store";
import { persistPositionResilient } from "@/lib/position-persist";
import { enqueueSyncEvents, enqueueSyncMutation } from "@/lib/sync-store";
import { SchedulerCore } from "@/workers/scheduler-core";

export interface RsvpReaderProps {
  documentId: string;
  /** Initial words per minute; the reader owns the control. */
  initialWpm?: number;
  /** A mode-switch anchor: the node to start presenting (from `?at=`, F3-05). */
  initialNodeAnchor?: string | null;
  /** The version the anchor was pinned to; a mismatch starts at the top honestly (F3-05). */
  anchorVersion?: number | null;
  /** An optional token ordinal refining the anchor to one exact word (F8-01 D9). */
  initialTokenOrdinal?: number | null;
}

/**
 * Validate the wire tokens into engine tokens. Shared by the network path and the offline path
 * (F6-01): a field that is not what the engine requires is an honest error, not a corrupt plan
 * (R3-token-cast-no-validation).
 */
function parseTimingTokens(tokens: Record<string, unknown>[]): TimingToken[] {
  return tokens.map((token, index) => {
    if (typeof token.node_stable_id !== "string" || token.node_stable_id === "") {
      throw new Error(`El token ${index} no tiene un node_stable_id válido.`);
    }
    if (typeof token.ordinal !== "number" || !Number.isSafeInteger(token.ordinal) || token.ordinal < 0) {
      throw new Error(`El token ${index} no tiene un ordinal válido.`);
    }
    if (typeof token.normalized_text !== "string") {
      throw new Error(`El token ${index} no tiene texto normalizado.`);
    }
    return { node_stable_id: token.node_stable_id, ordinal: token.ordinal, normalized_text: token.normalized_text };
  });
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

export function RsvpReader({
  documentId,
  initialWpm = 300,
  initialNodeAnchor,
  anchorVersion,
  initialTokenOrdinal,
}: RsvpReaderProps) {
  const [wpm, setWpm] = useState(initialWpm);
  const [playback, setPlayback] = useState<PlaybackState>({ kind: "loading" });
  const [frameIndex, setFrameIndex] = useState(0);
  const [startFrame, setStartFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  // The remappable key map (F6-03 S1): loaded once at mount, persisted through the reader-keys core.
  const [keymap, setKeymap] = useState<ReaderKeymap>(() => loadKeymap());
  // Reading preferences (F6-03 S3/S4): the reader applies the class and variable on its own container.
  const [highContrast, setHighContrast] = useState(() => loadContrast());
  const [fontScale, setFontScale] = useState<FontScale>(() => loadFontScale());
  const { locale } = useUiLocale();
  const router = useRouter();
  // The version's BCP-47 language — reading-direction evidence (F6-04 S3), never the UI locale.
  const [documentLanguage, setDocumentLanguage] = useState<string | null>(null);
  // The server's active model policy (S6): the API decides whether the support note applies;
  // null (stale contract) keeps the note, matching the pre-contract behaviour.
  const [modelMode, setModelMode] = useState<string | null>(null);
  const [driftWarning, setDriftWarning] = useState<string | null>(null);
  // Reader progress (F8-01, ADR 0041 D6): chapter map from the document's node list, and the
  // real measured rate — presented words over actually elapsed play time.
  const [chapters, setChapters] = useState<ChapterMap | null>(null);
  const [measuredRate, setMeasuredRate] = useState<number | null>(null);
  // Focus mode (F8-01, ADR 0041 D3): pointer movement peeks the hidden chrome for 1.8 s.
  const [peeking, setPeeking] = useState(false);
  const peekTimerRef = useRef<number | null>(null);
  const shownWordsRef = useRef(0);
  const playMsRef = useRef(0);
  const playStartRef = useRef<number | null>(null);
  const transportRef = useRef<SchedulerTransport | null>(null);
  const planRef = useRef<TimingPlan | null>(null);
  const recorderRef = useRef<ReadingEventRecorder | null>(null);
  const versionRef = useRef<number | null>(null);

  const handleEvent = useCallback((event: { type: string; frameIndex?: number; lagMs?: number }) => {
    switch (event.type) {
      case "frame": {
        const nextIndex = event.frameIndex ?? 0;
        setFrameIndex(nextIndex);
        shownWordsRef.current += planRef.current?.frames[nextIndex]?.tokens.length ?? 0;
        break;
      }
      case "paused":
        setPlaying(false);
        break;
      case "ended": {
        setPlaying(false);
        if (playStartRef.current !== null) {
          playMsRef.current += performance.now() - playStartRef.current;
          playStartRef.current = null;
        }
        setMeasuredRate(measuredWpm(shownWordsRef.current, playMsRef.current));
        trackEndedRef.current?.();
        persistPositionRef.current?.();
        break;
      }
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
      // A worker that dies at load or mid-session must not leave a dead UI: degrade to the
      // main-thread transport, the same core without the worker (R3-worker-no-onerror).
      worker.onerror = () => {
        worker.terminate();
        transportRef.current = new LocalTransport(handleEvent);
      };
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
        setDocumentLanguage(response.language ?? null);
        setModelMode(response.model_mode ?? null);
        if (response.tokens.length === 0) {
          setPlayback({ kind: "error", message: "El documento no tiene tokens para reproducir." });
          return;
        }
        // Token payloads are open objects on the wire; the canonical model closes them.
        const tokens: TimingToken[] = parseTimingTokens(response.tokens);
        const plan = buildPlan(tokens, { wpm, chunk_size: 1, policy: POLICY_VERSION });
        planRef.current = plan;
        versionRef.current = response.version;
        restoreAnchor(plan, response.version);
        setPlayback({ kind: "ready", plan });
      } catch (error) {
        if (cancelled) {
          return;
        }
        // CHECK 1.7: a 401 means the session is gone — go to login instead of a raw error.
        if (isUnauthenticated(error)) {
          redirectToLogin();
          return;
        }
        // Offline fallback (F6-01, ADR 0034 D3): a downloaded document reads its stored copy only
        // when the network is unreachable. A server that answered with an HTTP error is not an
        // offline state — falling back there would mask the real failure behind the stored copy
        // (cleanup round 3, P1 item 1). Without a download, the state stays honest: the real
        // error plus the way out, never a silent failure (D7).
        const failure = classifyLoadFailure(error);
        const payload = await getDownloadedDocument(documentId).catch(() => null);
        if (failure.kind === "network" && payload !== null && payload.tokens.length > 0) {
          try {
            const plan = buildPlan(parseTimingTokens(payload.tokens as Record<string, unknown>[]), {
              wpm,
              chunk_size: 1,
              policy: POLICY_VERSION,
            });
            planRef.current = plan;
            versionRef.current = payload.version;
            restoreAnchor(plan, payload.version);
            setPlayback({ kind: "ready", plan });
            return;
          } catch {
            // A stored payload that no longer parses is an honest error below.
          }
        }
        // The offline guidance applies only when the reader is truly offline with no stored copy
        // to fall back to; every other failure keeps its own honest message (F6-01 D7).
        const offlineWithoutStoredCopy = failure.kind === "network" && payload === null;
        const offlineHint = offlineWithoutStoredCopy
          ? " Si estás sin conexión, descarga el documento desde la biblioteca para leerlo offline."
          : "";
        setPlayback({ kind: "error", message: `${failure.message}${offlineHint}` });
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

  const persistPositionRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    persistPositionRef.current = () => persistPosition(frameIndex);
  });

  // The recorder exists only while a plan is being played; page hide flushes first (F3-04).
  useEffect(() => {
    if (playback.kind !== "ready") {
      return;
    }
    const sessionId = crypto.randomUUID();
    const recorder = new ReadingEventRecorder({
      documentId,
      sessionId,
      deviceId: ensureDeviceId(),
      // F6-02 (ADR 0035 D2): a retryably-failed batch is captured durably, keyed by each
      // event's own id — the server dedups on it, so the in-memory retry and the queue drain
      // can both deliver without duplicating (S2).
      onDurableCapture: (events) => {
        // S8: one rejection never abandons the rest of the batch — the helper counts failures
        // and keeps capturing, safe because the server dedups on client IDs.
        void enqueueSyncEvents(
          events.map((event) => ({
            client_mutation_id: event.id,
            device_id: ensureDeviceId(),
            kind: "reading-event" as const,
            payload: { document_id: documentId, session_id: sessionId, event } as unknown as Record<string, unknown>,
            created_at: event.occurred_at,
          })),
        );
      },
    });
    recorderRef.current = recorder;
    const onHide = () => void recorder.flush();
    document.addEventListener("visibilitychange", onHide);
    // pagehide is the last reliable flush point on unload; keepalive lets it complete off-page.
    window.addEventListener("pagehide", onHide);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", onHide);
      recorder.dispose();
      void recorder.flush();
      recorderRef.current = null;
    };
  }, [playback.kind, documentId]);

  const trackEvent = useCallback((type: "playback_started" | "playback_paused" | "playback_ended" | "seek", version?: number) => {
    recorderRef.current?.record(type, undefined, version);
  }, []);
  const trackEndedRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    trackEndedRef.current = () => trackEvent("playback_ended");
  });

  // Persist the resumable position (F3-04): best-effort, never blocks playback. A failed PUT is
  // captured durably (F6-02): the sync loop replays it on reconnect, so an offline moment never
  // loses the position.
  const persistPosition = useCallback(
    (index: number) => {
      const plan = planRef.current;
      if (plan === null) {
        return;
      }
      const anchor = frameToNodeAnchor(plan, index);
      if (anchor === null) {
        return;
      }
      void persistPositionResilient(
        {
          documentId,
          body: {
            device_id: ensureDeviceId(),
            version: versionRef.current ?? 1,
            node_stable_id: anchor,
            token_ordinal: plan.frames[Math.min(index, plan.frames.length - 1)].tokens[0].ordinal,
            mode: "rsvp",
          },
        },
        {
          post: async (body) => {
            const response = await fetch(`/api/v1/documents/${encodeURIComponent(documentId)}/reading/position`, {
              method: "PUT",
              headers: csrfWriteHeaders({ "Content-Type": "application/json" }),
              credentials: "include",
              body: JSON.stringify(body),
            });
            if (!response.ok) {
              throw new Error(`position persist failed (${response.status})`);
            }
          },
          enqueue: enqueueSyncMutation,
          newId: () => crypto.randomUUID(),
        },
      ).catch(() => undefined); // playback is never blocked by persistence (F3-04)
    },
    [documentId],
  );

  // Chapter data (F8-01, ADR 0041 D6): best-effort node list walked to the end; any failure or
  // an offline state without a download degrades the bar to a plain scrubber, never an error.
  const chapterPlan = playback.kind === "ready" ? playback.plan : null;
  useEffect(() => {
    if (chapterPlan === null) {
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        let nodes: { stable_id: string; type: string }[] = [];
        let cursor: string | undefined;
        let complete = false;
        for (let page = 0; page < 1000; page += 1) {
          const response = await contentPage("", documentId, cursor);
          nodes = nodes.concat(response.nodes as { stable_id: string; type: string }[]);
          if (!response.has_more) {
            complete = true;
            break;
          }
          cursor = response.next_cursor ?? undefined;
          if (cursor === undefined) {
            break;
          }
        }
        if (!cancelled) {
          setChapters(chapterMap(nodes, chapterPlan, { complete }));
        }
      } catch {
        const payload = await getDownloadedDocument(documentId).catch(() => null);
        if (!cancelled) {
          setChapters(
            payload !== null
              ? chapterMap(payload.nodes as { stable_id: string; type: string }[], chapterPlan, {
                  complete: true,
                })
              : null,
          );
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [chapterPlan, documentId]);
  // F3-05 anchor restoration, shared by the network and offline paths (round-3 finding 17):
  // a version match — or an unpinned anchor — lands the switch on the same semantic location,
  // and the anchor sets what is on screen before the first play.
  const restoreAnchor = useCallback(
    (plan: TimingPlan, version: number) => {
      let start = 0;
      if (initialNodeAnchor && (anchorVersion === undefined || anchorVersion === null || anchorVersion === version)) {
        if (initialTokenOrdinal != null) {
          // The word-click refinement (F8-01 D9): the exact frame presenting that token, falling
          // back to the node anchor when the ordinal has no frame (honest degrade, D9).
          const exact = frameIndexForToken(plan, {
            node_stable_id: initialNodeAnchor,
            ordinal: initialTokenOrdinal,
            normalized_text: "",
          });
          start = exact ?? nodeToFrameIndex(plan, initialNodeAnchor);
        } else {
          start = nodeToFrameIndex(plan, initialNodeAnchor);
        }
      }
      setStartFrame(start);
      if (start > 0) {
        setFrameIndex(start);
      }
    },
    [initialNodeAnchor, anchorVersion, initialTokenOrdinal],
  );

  const start = useCallback(
    (frameIndex = 0) => {
      const plan = planRef.current;
      if (plan === null) {
        return;
      }
      // A fresh run measures its own rate: the words and time before it are a different run.
      shownWordsRef.current = 0;
      playMsRef.current = 0;
      playStartRef.current = performance.now();
      setMeasuredRate(null);
      setDriftWarning(null);
      send({ type: "start", plan, frameIndex });
      setPlaying(true);
      trackEvent("playback_started");
    },
    [send, trackEvent],
  );

  const pause = useCallback(() => {
    send({ type: "pause" });
    setPlaying(false);
    setPeeking(false);
    if (peekTimerRef.current !== null) {
      clearTimeout(peekTimerRef.current);
      peekTimerRef.current = null;
    }
    if (playStartRef.current !== null) {
      playMsRef.current += performance.now() - playStartRef.current;
      playStartRef.current = null;
    }
    setMeasuredRate(measuredWpm(shownWordsRef.current, playMsRef.current));
    trackEvent("playback_paused");
    persistPosition(frameIndex);
  }, [frameIndex, persistPosition, send, trackEvent]);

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
      persistPosition(clamped);
    },
    [persistPosition, playing, send, trackEvent],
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

  // Focus mode peek (F8-01 S3): one pointer movement shows the chrome for 1.8 s, then it hides
  // again. Keyboard focus never hides — the CSS :focus-within rule pulls the chrome back.
  const handlePointerMove = useCallback(() => {
    if (!playing) {
      return;
    }
    setPeeking(true);
    if (peekTimerRef.current !== null) {
      clearTimeout(peekTimerRef.current);
    }
    peekTimerRef.current = window.setTimeout(() => setPeeking(false), 1_800);
  }, [playing]);

  useEffect(
    () => () => {
      if (peekTimerRef.current !== null) {
        clearTimeout(peekTimerRef.current);
      }
    },
    [],
  );

  // Space toggles; arrows move by sentence. Bound on the container so the page never scrolls.
  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      const plan = planRef.current;
      if (plan === null) {
        return; // no plan yet: nothing to navigate
      }
      const action = actionForKey(event.key, keymap);
      if (action === null) {
        return;
      }
      event.preventDefault();
      if (action === "toggle-play") {
        if (playing) {
          pause();
        } else {
          start(frameIndex || startFrame);
        }
      } else if (action === "seek-forward") {
        // Sentence semantics (F8-01, ADR 0041 D5): the directional actions move by sentence.
        seek(nextSentenceFrame(plan, frameIndex));
      } else if (action === "speed-up") {
        changeWpm(wpm + WPM_STEP);
      } else if (action === "speed-down") {
        changeWpm(wpm - WPM_STEP);
      } else if (action === "open-traditional") {
        // The maqueta's T: switch modes at the current semantic position (F3-05 contract).
        router.push(
          otherModeHref(documentId, "rsvp", frameToNodeAnchor(plan, frameIndex), versionRef.current),
        );
      } else {
        seek(previousSentenceFrame(plan, frameIndex));
      }
    },
    [changeWpm, documentId, frameIndex, keymap, pause, playing, router, seek, start, startFrame, wpm],
  );

  const handleRebind = useCallback(
    (action: ReaderKeyAction, key: string) => {
      const result = rebindKeymap(keymap, action, key);
      if (result.ok) {
        setKeymap(result.map);
        saveKeymap(result.map);
      }
      return result;
    },
    [keymap],
  );

  const handleContrastChange = useCallback((value: boolean) => {
    setHighContrast(value);
    saveContrast(value);
  }, []);

  const handleScaleChange = useCallback((value: FontScale) => {
    setFontScale(value);
    saveFontScale(value);
  }, []);

  if (playback.kind === "loading") {
    return <p role="status">{t(locale, "reader.loading")}</p>;
  }
  if (playback.kind === "error") {
    return (
      <div role="alert">
        <p>{t(locale, "reader.error")}</p>
        <p>{playback.message}</p>
      </div>
    );
  }

  const plan = playback.plan;
  const frame = plan.frames[Math.min(frameIndex, plan.frames.length - 1)];
  // Pause context (F8-01 S4): the words of the sentence containing the current frame.
  const [contextStart, contextEnd] = currentSentenceRange(plan, Math.min(frameIndex, plan.frames.length - 1));
  const contextWords = plan.frames
    .slice(contextStart, contextEnd)
    .map((contextFrame, position) => ({
      index: contextStart + position,
      text: contextFrame.tokens.map((token) => token.normalized_text).join(" "),
    }));
  const word = frame.tokens.map((token) => token.normalized_text).join(" ");
  const pivotToken = frame.tokens[frame.orp?.token_index ?? 0];
  const pivotText = pivotToken.normalized_text;
  const pivotIndex = frame.orp?.char_index ?? 0;
  const before = pivotText.slice(0, pivotIndex);
  const pivot = [...pivotText].slice(pivotIndex, pivotIndex + 1).join("");
  const after = [...pivotText].slice(pivotIndex + 1).join("");
  const totalFrames = plan.frames.length;
  const safeIndex = Math.min(frameIndex, totalFrames - 1);
  const percent = totalFrames > 1 ? Math.round((safeIndex / (totalFrames - 1)) * 100) : 100;
  const remainingMinutes = Math.round(remainingMs(plan, safeIndex) / 60_000);
  const remainingLabel =
    remainingMinutes < 1 ? t(locale, "reader.underMinute") : `${remainingMinutes} min`;
  const currentChapter = chapters !== null ? chapters.chapterOfFrame(safeIndex) + 1 : null;

  const wordDisplay =
    frame.tokens.length === 1 ? (
      <>
        <span className="rsvp-orp-lead" data-testid="rsvp-orp-lead">
          {before}
        </span>
        <span className="rsvp-orp" data-testid="rsvp-orp-pivot" aria-hidden="true">
          {pivot}
        </span>
        <span className="rsvp-orp-post" data-testid="rsvp-orp-post">
          {after}
        </span>
      </>
    ) : (
      <>{word}</>
    );

  return (
    <div
      className={`rsvp-playback${highContrast ? " rsvp-high-contrast" : ""}${
        playing ? " rsvp-playing" : ""
      }${peeking ? " rsvp-peek" : ""}`}
      style={{ "--rsvp-reader-font-scale": fontScale } as CSSProperties}
      // Reading direction belongs to the content (F6-04 S3); without evidence it stays LTR.
      dir={isRtlLanguage(documentLanguage) ? "rtl" : "ltr"}
      onKeyDown={onKeyDown}
      onPointerMove={handlePointerMove}
      tabIndex={-1}
      data-testid="rsvp-playback"
    >
      {/* Pivot-fixed stage (F8-01, ADR 0041 D1): the reticles' center marks frame the word and
          the three-column grid keeps the ORP letter at the same screen position every frame. */}
      <div className="rsvp-stage" data-testid="rsvp-stage">
        <div className="rsvp-reticle rsvp-reticle-top" aria-hidden="true" />
        <p className="rsvp-frame" data-testid="rsvp-frame" aria-live="off">
          {wordDisplay}
        </p>
        <div className="rsvp-reticle rsvp-reticle-bottom" aria-hidden="true" />
      </div>
      {/* Pause context (F8-01, ADR 0041 D4): the full sentence with the current word highlighted;
          any word click seeks to that word's frame. Hidden while playing (S4). */}
      {!playing ? (
        <div className="rsvp-context" data-testid="rsvp-context">
          {contextWords.map((word, position) => (
            <span key={word.index}>
              {position > 0 ? " " : null}
              <span
                className={`rsvp-context-word${word.index === frameIndex ? " rsvp-context-current" : ""}`}
                data-frame={word.index}
                onClick={() => seek(word.index)}
              >
                {word.text}
              </span>
            </span>
          ))}
        </div>
      ) : null}
      {/* Reader progress (F8-01, ADR 0041 D6): chapter, percent, and time remaining computed from
          the plan's own durations; on pause, the real measured rate. */}
      <div className="rsvp-frame-meta rsvp-meta rsvp-chrome" data-testid="rsvp-meta">
        <span>
          {currentChapter !== null
            ? `${t(locale, "reader.chapter", { current: currentChapter, total: chapters?.count ?? 0 })} · `
            : ""}
          {percent} %
        </span>
        <span>
          {t(locale, "reader.remaining", { time: remainingLabel })}
          {measuredRate !== null
            ? ` · ${t(locale, "reader.realRate", { rate: measuredRate })}`
            : ` · ${t(locale, "reader.effectiveRate", { rate: plan.rates.effective_wpm })}`}
        </span>
      </div>
      {/* The timing model's support level for this document's language (F6-04 S5): an explicit
          label — validated, experimental, or unsupported — that never blocks playback. Hidden
          while the server reports the model policy as disabled (S6): there is no active model
          to validate anything. */}
      {modelMode !== "disabled" ? (
        <p role="note" className="rsvp-support-level" data-testid="rsvp-support-level">
          {t(locale, `support.${supportLevel(documentLanguage)}` as MessageKey)}
        </p>
      ) : null}
      {driftWarning !== null ? (
        <p role="status" className="rsvp-drift" data-testid="rsvp-drift">
          {driftWarning}
        </p>
      ) : null}
      <div className="rsvp-controls rsvp-chrome">
        <button type="button" onClick={() => seek(0)} aria-label={t(locale, "reader.start")}>
          ⏮
        </button>
        <button type="button" onClick={() => seek(previousSentenceFrame(plan, frameIndex))} aria-label={t(locale, "reader.prevSentence")}>
          ◀◀
        </button>
        <button
          type="button"
          onClick={() => (playing ? pause() : start(frameIndex || startFrame))}
          aria-label={playing ? t(locale, "reader.pause") : t(locale, "reader.play")}
          data-testid="rsvp-play-pause"
          className="rsvp-play"
        >
          {playing ? "⏸" : "▶"}
        </button>
        <button type="button" onClick={() => seek(nextSentenceFrame(plan, frameIndex))} aria-label={t(locale, "reader.nextSentence")}>
          ▶▶
        </button>
        <label>
          {t(locale, "reader.wpmLabel")}
          <input
            type="range"
            min={MIN_WPM}
            max={MAX_WPM}
            step={WPM_STEP}
            value={wpm}
            onChange={(event) => changeWpm(Number(event.target.value))}
            aria-label={t(locale, "reader.wpmAria")}
          />
        </label>
      </div>
      <div className="rsvp-chrome rsvp-reader-extras">
        <KeymapControls keymap={keymap} onRebind={handleRebind} />
        <ReadingPreferences
          contrast={highContrast}
          fontScale={fontScale}
          onContrastChange={handleContrastChange}
          onScaleChange={handleScaleChange}
        />
        <ThemeToggle />
      </div>
      <div className="rsvp-scrubber-wrap rsvp-chrome">
        {chapters !== null ? (
          <div className="rsvp-ticks" data-testid="rsvp-ticks" aria-hidden="true">
            {chapters.tickPercents.map((tick, tickIndex) => (
              <span key={`${tick}-${tickIndex}`} style={{ left: `${tick}%` }} />
            ))}
          </div>
        ) : null}
        <input
          type="range"
          min={0}
          max={plan.frames.length - 1}
          value={frameIndex}
          onChange={(event) => seek(Number(event.target.value))}
          aria-label={t(locale, "reader.positionAria")}
          className="rsvp-scrubber"
        />
      </div>
      <div className="rsvp-chrome rsvp-mode-wrap">
        <ModeSwitch
          documentId={documentId}
          currentMode="rsvp"
          anchor={frameToNodeAnchor(plan, frameIndex)}
          version={versionRef.current}
        />
      </div>
    </div>
  );
}
