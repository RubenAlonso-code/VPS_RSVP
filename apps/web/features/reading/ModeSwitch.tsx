/** The mode switch control (package F3-05): one anchor-preserving link to the other mode. */

import Link from "next/link";

import { otherModeHref } from "./mode-sync";
import { t } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

export interface ModeSwitchProps {
  documentId: string;
  currentMode: "traditional" | "rsvp";
  /** The current semantic anchor: node `stable_id` in both modes (F3-05 contract). */
  anchor: string | null;
  version?: number | null;
}

export function ModeSwitch({ documentId, currentMode, anchor, version }: ModeSwitchProps) {
  const { locale } = useUiLocale();
  const label = t(locale, currentMode === "traditional" ? "mode.toRsvp" : "mode.toTraditional");
  return (
    <Link
      href={otherModeHref(documentId, currentMode, anchor, version)}
      className="rsvp-mode-switch"
      data-testid="mode-switch"
      aria-label={label}
    >
      {label}
    </Link>
  );
}
