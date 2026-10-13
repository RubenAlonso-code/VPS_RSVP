/** The mode switch control (package F3-05): one anchor-preserving link to the other mode. */

import Link from "next/link";

import { otherModeHref } from "./mode-sync";

export interface ModeSwitchProps {
  documentId: string;
  currentMode: "traditional" | "rsvp";
  /** The current semantic anchor: node `stable_id` in both modes (F3-05 contract). */
  anchor: string | null;
  version?: number | null;
}

const LABELS = {
  traditional: "Cambiar a lectura RSVP",
  rsvp: "Cambiar a lectura tradicional",
} as const;

export function ModeSwitch({ documentId, currentMode, anchor, version }: ModeSwitchProps) {
  return (
    <Link
      href={otherModeHref(documentId, currentMode, anchor, version)}
      className="rsvp-mode-switch"
      data-testid="mode-switch"
      aria-label={LABELS[currentMode]}
    >
      {LABELS[currentMode]}
    </Link>
  );
}
