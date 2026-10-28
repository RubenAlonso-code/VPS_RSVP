/**
 * The traditional reader (package F3-01): an accessible, scrollable view over canonical content.
 *
 * Contracts it pins:
 * - pages load in document order and append; the traversal is cursor-pinned to one version (F2-04),
 * - the IntersectionObserver sentinel auto-follows `next_cursor`, with a manual button as the
 *   no-observer fallback so content is reachable on every device,
 * - keyboard navigation (j/k, arrows, Home/End) moves focus block by block and never scrolls the
 *   focus out of view (the plan's virtualization risk note),
 * - the reading position anchor is the topmost visible block's `stable_id`, restorable from `?at=`
 *   on mount — the same identity F3-05 will store for cross-mode and cross-device resume.
 */

"use client";

import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";

import { asCanonicalNodes, contentPage, type CanonicalNode, type ContentPageResponse } from "@/lib/api";
import { isUnauthenticated, redirectToLogin } from "@/lib/auth-redirect";
import { getDownloadedDocument } from "@/lib/offline-store";
import { CanonicalBlock, ReaderLinkScope } from "@/features/reader/CanonicalBlocks";
import { ModeSwitch } from "@/features/reading/ModeSwitch";
import { ThemeToggle } from "@/features/reader/ThemeToggle";
import { ReadingPreferences } from "@/features/reader/ReadingPreferences";
import {
  loadContrast,
  loadFontScale,
  saveContrast,
  saveFontScale,
  type FontScale,
} from "@/lib/reader-prefs";
import { t } from "@/lib/i18n-core";
import { isRtlLanguage } from "@/lib/reading-direction";
import { useRouter } from "next/navigation";
import { otherModeHref } from "@/features/reading/mode-sync";
import { useUiLocale } from "@/lib/ui-locale";

export interface TraditionalReaderProps {
  /** The public API base (`API_BASE_URL`). */
  baseUrl: string;
  documentId: string;
  /** Optional start anchor: the `stable_id` to scroll to on mount (from `?at=`). */
  initialAnchor?: string | null;
}

interface ReaderState {
  nodes: CanonicalNode[];
  nextCursor: string | null;
  hasMore: boolean;
  versionId: string | null;
  /** The version's numeric identity, for the word-click links' `?v=` pin (F8-01 D9). */
  version: number | null;
  /** The version's BCP-47 language, when known — reading-direction evidence (F6-04 S3). */
  language: string | null;
  status: "loading" | "ready" | "error";
  error: string | null;
}

export function TraditionalReader({ baseUrl, documentId, initialAnchor }: TraditionalReaderProps) {
  const [state, setState] = useState<ReaderState>({
    nodes: [],
    nextCursor: null,
    hasMore: false,
    versionId: null,
    version: null,
    language: null,
    status: "loading",
    error: null,
  });
  const [anchor, setAnchor] = useState<string | null>(null);
  // Reading preferences (F6-03 S3/S4): the reader applies the class and variable on its own container.
  const [highContrast, setHighContrast] = useState(() => loadContrast());
  const [fontScale, setFontScale] = useState<FontScale>(() => loadFontScale());
  const { locale } = useUiLocale();
  const router = useRouter();
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const busyRef = useRef(false);

  // --- loading ----------------------------------------------------------------------------------

  const load = useCallback(
    async (cursor?: string) => {
      if (busyRef.current) {
        return; // one in-flight page at a time: order is document order, never interleave
      }
      busyRef.current = true;
      try {
        const page: ContentPageResponse = await contentPage(baseUrl, documentId, cursor);
        setState((previous) => {
          if (previous.versionId !== null && previous.versionId !== page.version_id) {
            // The cursor pins the traversal to one version; a different version id means the
            // request escaped its pin, which is a bug, not new content.
            return { ...previous, status: "error", error: "La versión del documento cambió durante la lectura." };
          }
          return {
            nodes: cursor === undefined ? asCanonicalNodes(page.nodes) : [...previous.nodes, ...asCanonicalNodes(page.nodes)],
            nextCursor: page.next_cursor,
            hasMore: page.has_more,
            versionId: page.version_id,
            version: typeof page.version === "number" ? page.version : null,
            language: page.language,
            status: "ready",
            error: null,
          };
        });
      } catch (error) {
        // CHECK 1.7: a 401 means the session is gone — go to login instead of a raw error.
        if (isUnauthenticated(error)) {
          redirectToLogin();
          return;
        }
        // Offline fallback (F6-01, ADR 0034 D3/D7): a downloaded document renders its stored copy
        // when the initial load fails — the download always collected every page, so there is
        // nothing more to load. Without a download the state stays honest: the real error plus
        // the way out, never a silent failure.
        if (cursor === undefined) {
          const payload = await getDownloadedDocument(documentId).catch(() => null);
          if (payload !== null && payload.nodes.length > 0) {
            setState({
              nodes: asCanonicalNodes(payload.nodes),
              nextCursor: null,
              hasMore: false,
              // The stored payload carries the version id the download was taken from (round-3
              // finding 27); payloads saved before the field existed normalize to null, leaving
              // an offline ?at= anchor honestly unpinned.
              versionId: payload.version_id,
              version: typeof payload.version === "number" ? payload.version : null,
              language: payload.language,
              status: "ready",
              error: null,
            });
            return; // finally clears the busy flag
          }
        }
        const original = error instanceof Error ? error.message : "Error desconocido.";
        setState((previous) => ({
          ...previous,
          status: "error",
          error:
            cursor === undefined
              ? `${original} Si estás sin conexión, descarga el documento desde la biblioteca para leerlo offline.`
              : original,
        }));
      } finally {
        busyRef.current = false;
      }
    },
    [baseUrl, documentId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // --- position anchor --------------------------------------------------------------------------

  // Restore from ?at= once the first page is on screen; a missing anchor is silent.
  useEffect(() => {
    if (state.status !== "ready" || !initialAnchor) {
      return;
    }
    const target = containerRef.current?.querySelector(`[data-stable-id="${CSS.escape(initialAnchor)}"]`);
    target?.scrollIntoView({ block: "start" });
    if (target instanceof HTMLElement) {
      target.focus({ preventScroll: true });
    }
    // Run once per (document, anchor) pair, after the first page renders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.status]);

  // The anchor is the topmost visible block. One observer over all blocks, re-armed when the node
  // list changes; entries fire on scroll and after page appends.
  useEffect(() => {
    const container = containerRef.current;
    if (container === null || state.nodes.length === 0) {
      return;
    }
    const blocks = Array.from(container.querySelectorAll<HTMLElement>("[data-stable-id]"));
    const visible = new Map<string, number>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = entry.target.getAttribute("data-stable-id");
          if (id !== null) {
            if (entry.isIntersecting) {
              visible.set(id, entry.boundingClientRect.top);
            } else {
              visible.delete(id);
            }
          }
        }
        let topmost: string | null = null;
        let top = Number.POSITIVE_INFINITY;
        for (const [id, elementTop] of visible) {
          if (elementTop < top) {
            top = elementTop;
            topmost = id;
          }
        }
        if (topmost !== null) {
          setAnchor(topmost);
        }
      },
      { rootMargin: "0px 0px -90% 0px" },
    );
    for (const block of blocks) {
      observer.observe(block);
    }
    return () => observer.disconnect();
  }, [state.nodes]);

  // --- infinite follow --------------------------------------------------------------------------

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (sentinel === null || !state.hasMore || typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && state.nextCursor !== null) {
          void load(state.nextCursor);
        }
      },
      { rootMargin: "400px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [state.hasMore, state.nextCursor, load]);

  // --- keyboard navigation ----------------------------------------------------------------------

  const moveFocus = useCallback((offset: number) => {
    const container = containerRef.current;
    if (container === null) {
      return;
    }
    const blocks = Array.from(container.querySelectorAll<HTMLElement>("[data-stable-id]"));
    if (blocks.length === 0) {
      return;
    }
    const current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    let index = current === null ? -1 : blocks.indexOf(current);
    if (index === -1) {
      // Focus outside the blocks: pick the block nearest the viewport top.
      const top = blocks
        .map((block, position) => ({ position, rect: block.getBoundingClientRect() }))
        .filter(({ rect }) => rect.bottom > 0)
        .sort((a, b) => a.rect.top - b.rect.top)[0];
      index = top === undefined ? 0 : top.position;
    } else {
      index += offset;
    }
    const next = blocks[Math.min(Math.max(index, 0), blocks.length - 1)];
    next?.focus({ preventScroll: false });
    next?.scrollIntoView({ block: "center" });
  }, []);

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      switch (event.key) {
        case "j":
        case "ArrowDown":
          event.preventDefault();
          moveFocus(1);
          break;
        case "k":
        case "ArrowUp":
          event.preventDefault();
          moveFocus(-1);
          break;
        case "Home":
          event.preventDefault();
          moveFocus(-Number.MAX_SAFE_INTEGER);
          break;
        case "End":
          event.preventDefault();
          moveFocus(Number.MAX_SAFE_INTEGER);
          break;
        case "Escape":
          // The maqueta's Esc: leave the traditional reading at the current anchor (F8-01 S7).
          event.preventDefault();
          router.push(otherModeHref(documentId, "traditional", anchor));
          break;
        default:
          break;
      }
    },
    [anchor, documentId, moveFocus, router],
  );

  // --- render -----------------------------------------------------------------------------------

  if (state.status === "loading" && state.nodes.length === 0) {
    return <p role="status">{t(locale, "trad.loading")}</p>;
  }
  if (state.status === "error" && state.nodes.length === 0) {
    return (
      <div role="alert">
        <p>{t(locale, "trad.error")}</p>
        <p>{state.error}</p>
        <button type="button" onClick={() => void load()}>
          Reintentar
        </button>
      </div>
    );
  }

  return (
    <article
      ref={containerRef}
      className={`rsvp-reader${highContrast ? " rsvp-high-contrast" : ""}`}
      style={{ "--rsvp-reader-font-scale": fontScale } as CSSProperties}
      // Reading direction belongs to the content (F6-04 S3): set from the document language,
      // never from the UI locale; without evidence it stays LTR.
      dir={isRtlLanguage(state.language) ? "rtl" : "ltr"}
      onKeyDown={onKeyDown}
      tabIndex={-1}
    >
      <div className="rsvp-reader-switch">
        <ModeSwitch documentId={documentId} currentMode="traditional" anchor={anchor} />
      </div>
      <ReaderLinkScope documentId={documentId} version={state.version}>
        {state.nodes.map((node) => (
          <CanonicalBlock key={node.stable_id} node={node} />
        ))}
      </ReaderLinkScope>
      {state.status === "error" && state.nodes.length > 0 ? (
        <div role="alert" className="rsvp-reader-partial">
          <p>Error al cargar la siguiente página: {state.error}</p>
        </div>
      ) : null}
      <div ref={sentinelRef} aria-hidden="true" />
      {state.hasMore ? (
        <button type="button" className="rsvp-load-more" onClick={() => void load(state.nextCursor ?? undefined)}>
          Cargar más
        </button>
      ) : (
        <p className="rsvp-reader-end" data-testid="reader-end">
          {t(locale, "trad.end")}
        </p>
      )}
      <ReadingPreferences
        contrast={highContrast}
        fontScale={fontScale}
        onContrastChange={(value) => {
          setHighContrast(value);
          saveContrast(value);
        }}
        onScaleChange={(value) => {
          setFontScale(value);
          saveFontScale(value);
        }}
      />
      <ThemeToggle />
      <span data-testid="position-anchor" data-anchor={anchor ?? ""} hidden />
    </article>
  );
}
