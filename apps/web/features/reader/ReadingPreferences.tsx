/**
 * The shared reading-preferences control (F6-03, ADR 0036 D3/D4, S3/S4).
 *
 * Exposes the manual high-contrast toggle and the font scale as pure callbacks: the component
 * never applies them itself — each reader applies the `rsvp-high-contrast` class and the
 * `--rsvp-reader-font-scale` variable on its own container.
 */
import { FONT_SCALES, type FontScale } from "@/lib/reader-prefs";

export function ReadingPreferences({
  contrast,
  fontScale,
  onContrastChange,
  onScaleChange,
}: {
  contrast: boolean;
  fontScale: FontScale;
  onContrastChange: (value: boolean) => void;
  onScaleChange: (value: FontScale) => void;
}) {
  return (
    <section aria-label="Preferencias de lectura" className="rsvp-prefs">
      <button
        type="button"
        data-testid="contrast-toggle"
        aria-pressed={contrast}
        onClick={() => onContrastChange(!contrast)}
      >
        Alto contraste
      </button>
      <span>Tamaño de texto</span>
      {FONT_SCALES.map((scale) => (
        <button
          key={scale}
          type="button"
          data-testid={`font-scale-${scale}`}
          aria-pressed={scale === fontScale}
          onClick={() => onScaleChange(scale)}
        >
          {Math.round(scale * 100)}%
        </button>
      ))}
    </section>
  );
}
