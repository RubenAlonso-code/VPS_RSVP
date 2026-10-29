import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// The page is a thin shell around the reader: the nav contract (S5) is what we pin here, not
// playback — the reader itself is stubbed out.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/features/rsvp/RsvpReader", () => ({
  RsvpReader: () => <div data-testid="rsvp-reader-stub" />,
}));

import RsvpPlaybackPage from "./page";

describe("RsvpPlaybackPage", () => {
  it("links back to the library home (S5)", async () => {
    render(<RsvpPlaybackPage params={Promise.resolve({ document_id: "doc-1" })} />);
    // The library is `/`: `/documents` has no route and 404s in production.
    const back = screen.getByRole("link", { name: "Volver a la biblioteca" });
    expect(back.getAttribute("href")).toBe("/");
  });
});
