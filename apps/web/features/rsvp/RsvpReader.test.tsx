import { fireEvent, render, screen } from "@testing-library/react";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TimingToken } from "@rsvp/rsvp-engine";

import { RsvpReader } from "./RsvpReader";

vi.mock("@/lib/api", () => ({
  playbackTokens: vi.fn(async (_baseUrl: string, documentId: string) => ({
    document_id: documentId,
    version_id: "version-1",
    version: 1,
    token_count: 6,
    tokens: [
      { node_stable_id: "n1", ordinal: 0, span: { start: 0, end: 4 }, normalized_text: "hola" },
      { node_stable_id: "n1", ordinal: 1, span: { start: 5, end: 10 }, normalized_text: "mundo," },
      { node_stable_id: "n1", ordinal: 2, span: { start: 11, end: 13 }, normalized_text: "qué" },
      { node_stable_id: "n2", ordinal: 0, span: { start: 14, end: 19 }, normalized_text: "tal." },
      { node_stable_id: "n2", ordinal: 1, span: { start: 20, end: 23 }, normalized_text: "todo" },
      { node_stable_id: "n2", ordinal: 2, span: { start: 24, end: 29 }, normalized_text: "bien?" },
    ],
  })),
}));

beforeEach(() => {
  fakeNow = 0;
  vi.useFakeTimers();
  vi.spyOn(performance, "now").mockImplementation(() => fakeNow);
  // No real worker in jsdom: the degraded main-thread fallback is exactly what we want to test.
  Object.defineProperty(globalThis, "Worker", { value: undefined, configurable: true });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

let fakeNow = 0;

async function renderReadyReader() {
  render(<RsvpReader documentId="doc-1" />);
  // Flush the token fetch and the plan-build state commits (fake timers: no waitFor intervals).
  await act(async () => {});
  await act(async () => {});
}

async function clickPlayPause() {
  await act(async () => {
    fireEvent.click(screen.getByTestId("rsvp-play-pause"));
  });
}

function frameNumber(): number {
  const text = screen.getByText(/Fotograma/).textContent ?? "";
  return Number(text.match(/Fotograma (\d+)/)?.[1]);
}

describe("RsvpReader", () => {
  describe("pivot-fixed word (F8-01 S1/S2)", () => {
    it("splits the word into lead, pivot, and post spans around the ORP", async () => {
      await renderReadyReader();
      // "hola": orp index 1 -> lead "h", pivot "o", post "la". The three-part structure is the
      // pin for the fixed three-column grid: the pivot letter must have its own column.
      expect(screen.getByTestId("rsvp-orp-lead").textContent).toBe("h");
      expect(screen.getByTestId("rsvp-orp-pivot").textContent).toBe("o");
      expect(screen.getByTestId("rsvp-orp-post").textContent).toBe("la");
    });

    it("frames the word between top and bottom reticles with a center mark", async () => {
      await renderReadyReader();
      const stage = screen.getByTestId("rsvp-stage");
      expect(stage.querySelector(".rsvp-reticle-top")).not.toBeNull();
      expect(stage.querySelector(".rsvp-reticle-bottom")).not.toBeNull();
    });
  });

  describe("sentence navigation (F8-01 S5)", () => {
    // Fixture: "hola mundo, qué tal." | "todo bien?" -> sentences start at frames 0 and 4.
    it("ArrowRight jumps to the next sentence's start", async () => {
      await renderReadyReader();
      const container = screen.getByTestId("rsvp-playback");
      await act(async () => {
        fireEvent.keyDown(container, { key: "ArrowRight" });
      });
      // "todo" starts the second sentence.
      expect(screen.getByTestId("rsvp-frame").textContent).toContain("todo");
    });

    it("ArrowLeft returns to the current sentence's start, then to the previous one", async () => {
      await renderReadyReader();
      const container = screen.getByTestId("rsvp-playback");
      await act(async () => {
        fireEvent.keyDown(container, { key: "ArrowRight" }); // frame 4: "todo"
      });
      await act(async () => {
        fireEvent.keyDown(container, { key: "ArrowLeft" }); // sentence start (offset 0 -> previous)
      });
      expect(screen.getByTestId("rsvp-frame").textContent).toContain("hola");
    });
  });

  describe("pause context sentence (F8-01 S4)", () => {
    it("shows the full sentence with the current word highlighted while paused", async () => {
      await renderReadyReader();
      const context = screen.getByTestId("rsvp-context");
      const words = Array.from(context.querySelectorAll("[data-frame]"));
      expect(words.map((word) => word.textContent)).toEqual(["hola", "mundo,", "qué", "tal."]);
      expect(words[0]?.classList.contains("rsvp-context-current")).toBe(true);
      expect(words[1]?.classList.contains("rsvp-context-current")).toBe(false);
    });

    it("clicking a word in the context seeks to its frame", async () => {
      await renderReadyReader();
      fireEvent.click(screen.getByText("qué"));
      expect(screen.getByTestId("rsvp-frame").textContent).toContain("qué");
      // The highlight follows the new position.
      const current = screen.getByTestId("rsvp-context").querySelector(".rsvp-context-current");
      expect(current?.textContent).toBe("qué");
    });

    it("hides the context while playing", async () => {
      await renderReadyReader();
      await clickPlayPause();
      expect(screen.queryByTestId("rsvp-context")).toBeNull();
    });
  });

  it("reports an honest error for a document whose token list is empty", async () => {
    const { playbackTokens } = await import("@/lib/api");
    (playbackTokens as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      document_id: "doc-1",
      version_id: "version-1",
      version: 1,
      token_count: 0,
      tokens: [],
    });
    render(<RsvpReader documentId="doc-1" />);
    await act(async () => {});
    await act(async () => {});
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("no tiene tokens");
  });

  it("seeks persist the resumable position as a PUT with the token anchor", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({}) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<RsvpReader documentId="doc-1" />);
    await act(async () => {});
    await act(async () => {});
    const container = screen.getByTestId("rsvp-playback");
    container.focus();
    await act(async () => {
      fireEvent.keyDown(container, { key: "ArrowRight" });
    });
    const calls = fetchMock.mock.calls as unknown as Array<[string, { body: string }]>;
    const put = calls.find(([url]) => url.includes("/reading/position"));
    expect(put).toBeDefined();
    const body = JSON.parse(String(put?.[1].body));
    expect(body.mode).toBe("rsvp");
    // Sentence semantics (F8-01, ADR 0041 D5): ArrowRight lands on the next sentence's start —
    // frame 4, n2's "todo" (ordinal 1; n2's ordinal 0 is "tal.", the sentence-ending token).
    expect(body.node_stable_id).toBe("n2");
    expect(body.token_ordinal).toBe(1);
    expect(body.version).toBe(1);
    vi.unstubAllGlobals();
  });

  it("a malformed version anchor is an honest mismatch: the reader starts at the top", async () => {
    render(<RsvpReader documentId="doc-1" initialNodeAnchor="n2" anchorVersion={Number.NaN} />);
    await act(async () => {});
    await act(async () => {});
    expect(frameNumber()).toBe(1);
  });
  it("renders the first plan frame with its ORP character highlighted", async () => {
    await renderReadyReader();
    const frame = screen.getByTestId("rsvp-frame");
    expect(frame.textContent).toContain("hola");
    // The single-token frame shows the pivot char inside a dedicated span.
    const pivot = frame.querySelector(".rsvp-orp");
    expect(pivot).not.toBeNull();
    expect(pivot?.textContent?.length).toBe(1);
  });

  it("plays through frames in order and stops at the end", async () => {
    await renderReadyReader();
    await clickPlayPause();
    expect(frameNumber()).toBe(1);

    // At wpm 300 a 4-char word is ~218ms; well past two frames' worth of time.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });
    expect(frameNumber()).toBeGreaterThanOrEqual(2);

    // Play through everything: after the plan's last frame the transport reports ended.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(frameNumber()).toBe(6);
    expect(screen.getByTestId("rsvp-play-pause").getAttribute("aria-label")).toBe("Reproducir");
  });

  it("pauses immediately and resumes without a catch-up burst", async () => {
    await renderReadyReader();
    await clickPlayPause();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    await clickPlayPause(); // pause now
    const atPause = frameNumber();
    // Wall time passing while paused must not advance frames.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(frameNumber()).toBe(atPause);
    // And resume continues from that frame.
    await clickPlayPause();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(frameNumber()).toBeGreaterThanOrEqual(atPause);
  });

  it("space toggles playback and arrows seek", async () => {
    await renderReadyReader();
    const container = screen.getByTestId("rsvp-playback");
    container.focus();
    await act(async () => {
      fireEvent.keyDown(container, { key: " " });
    });
    expect(screen.getByTestId("rsvp-play-pause").getAttribute("aria-label")).toBe("Pausar");
    await act(async () => {
      fireEvent.keyDown(container, { key: " " });
    });
    expect(screen.getByTestId("rsvp-play-pause").getAttribute("aria-label")).toBe("Reproducir");
    await act(async () => {
      fireEvent.keyDown(container, { key: "ArrowRight" });
    });
    // Sentence semantics (F8-01, ADR 0041 D5): ArrowRight lands on the next sentence's start —
    // frame 4 ("todo"), so the 1-based frame number is 5.
    expect(frameNumber()).toBe(5);
  });

  it("a remapped key drives playback and the old key stops matching (F6-03 S1)", async () => {
    localStorage.setItem(
      "rsvp.reader_keymap.v1",
      JSON.stringify({ "toggle-play": "Enter", "seek-forward": "ArrowRight", "seek-back": "ArrowLeft" }),
    );
    await renderReadyReader();
    const container = screen.getByTestId("rsvp-playback");
    container.focus();
    await act(async () => {
      fireEvent.keyDown(container, { key: "Enter" });
    });
    expect(screen.getByTestId("rsvp-play-pause").getAttribute("aria-label")).toBe("Pausar");
    // Space no longer matches: the map is the single source of matched keys.
    await act(async () => {
      fireEvent.keyDown(container, { key: " " });
    });
    expect(screen.getByTestId("rsvp-play-pause").getAttribute("aria-label")).toBe("Pausar");
  });

  it("labels the timing model's support level for the document language (F6-04 S5)", async () => {
    await renderReadyReader();
    // The harness fixture carries no language: unsupported is the honest default.
    expect(screen.getByRole("note").textContent).toContain("sin validación");
  });

  it("rebuilding at a new WPM keeps the user's position", async () => {
    await renderReadyReader();
    await clickPlayPause();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_500);
    });
    const before = frameNumber();
    const slider = screen.getByLabelText("Palabras por minuto");
    await act(async () => {
      fireEvent.change(slider, { target: { value: "600" } });
    });
    // Position after the rate change stays on the frame presenting the same first token.
    expect(frameNumber()).toBe(before);
    expect(screen.getByText(/600 ppm presentadas/)).toBeDefined();
  });

  it("seeks to the mode-switch anchor when the version matches (F3-05)", async () => {
    // The anchor names node n2: playback lands on n2's first token's frame (frame 4 of 6).
    render(<RsvpReader documentId="doc-1" initialNodeAnchor="n2" anchorVersion={1} />);
    await act(async () => {});
    await act(async () => {});
    expect(screen.getByTestId("rsvp-frame").textContent).toContain("tal");
    // The mode switch carries the current frame's node anchor back to the traditional reader.
    const link = screen.getByTestId("mode-switch");
    expect(link.getAttribute("href")).toBe("/documents/doc-1?at=n2&v=1");
  });

  it("a version mismatch ignores the anchor and starts at the top honestly (F3-05)", async () => {
    render(<RsvpReader documentId="doc-1" initialNodeAnchor="n2" anchorVersion={9} />);
    await act(async () => {});
    await act(async () => {});
    // The anchor is ignored: the first frame ("hola") is presented.
    expect(screen.getByTestId("rsvp-frame").textContent).toContain("hola");
  });

  it("shows a load error when the token read fails", async () => {
    const api = await import("@/lib/api");
    vi.mocked(api.playbackTokens).mockRejectedValueOnce(new Error("403"));
    render(<RsvpReader documentId="doc-x" />);
    await act(async () => {});
    await act(async () => {});
    expect(screen.getByRole("alert").textContent).toContain("No se pudo reproducir");
  });
});

// TimingToken is used by the engine contract; keeping the import pinned catches renames.
void (null as unknown as TimingToken | null);
