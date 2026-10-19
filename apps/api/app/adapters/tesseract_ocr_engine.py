"""The local OCR adapter: pdftoppm rasterizer + tesseract CLI (package F4-05, ADR 0025 D3).

Two thin subprocess wrappers, each one page per call, each under its own wall-clock budget:

- `PdfRasterizer.render_page` renders one PDF page to PNG with `pdftoppm` (installed on the
  deployment host; checked at call time),
- `TesseractCliOcrEngine.recognize_page` runs `tesseract` over one PNG in TSV mode and returns the
  recognized text plus the mean word confidence in [0.0, 1.0].

Every page image is an ephemeral temp file deleted before the call returns — "stored privately"
reduces to *not stored at all* (ADR 0025 D3). Binary availability is checked at call time and
raises `OcrEngineUnavailable` honestly, so a deployment without tesseract degrades visibly
(ADR 0025 D6) instead of pretending. All failures are the typed `OcrUnavailable` family; the
orchestrator counts them per page and never re-raises.
"""

from __future__ import annotations

import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

from app.adapters.ocr_engine import (
    OcrEngineUnavailable,
    OcrFailed,
    OcrPageResult,
    OcrTimeout,
    OcrUnavailable,
)

# One subprocess call, one page: generous for legitimate documents, hostile to runaway ones.
_SUBPROCESS_TIMEOUT_SECONDS = 30.0


def _run(command: list[str], *, binary: str) -> str:
    """Run one budgeted subprocess, mapping every failure to the typed OCR family."""
    if shutil.which(binary) is None:
        raise OcrEngineUnavailable(f"{binary} binary not found on PATH; OCR degrades honestly")
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            check=True,
            timeout=_SUBPROCESS_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise OcrTimeout(f"{binary} exceeded its {_SUBPROCESS_TIMEOUT_SECONDS}s budget") from error
    except subprocess.CalledProcessError as error:
        stderr = error.stderr.decode(errors="replace").strip() if error.stderr else ""
        raise OcrFailed(f"{binary} failed ({stderr or error.returncode})") from error
    except OSError as error:
        raise OcrEngineUnavailable(f"{binary} could not start ({error})") from error
    except Exception as error:
        raise OcrFailed(f"{binary} failed unexpectedly ({type(error).__name__}: {error})") from error
    return completed.stdout.decode(errors="replace")


class PdfRasterizer:
    """Render one PDF page to PNG bytes with pdftoppm, under a per-call budget."""

    def render_page(self, data: bytes, page: int, *, dpi: int = 200) -> bytes:
        """Render 1-based `page` of `data` to PNG; raises the typed OCR failures on any problem."""
        with tempfile.TemporaryDirectory(prefix="rsvp-ocr-") as tmp:
            pdf_path = Path(tmp) / "input.pdf"
            prefix = Path(tmp) / "page"
            pdf_path.write_bytes(data)
            output = _run(
                [
                    "pdftoppm",
                    "-png",
                    "-r",
                    str(dpi),
                    "-f",
                    str(page),
                    "-l",
                    str(page),
                    str(pdf_path),
                    str(prefix),
                ],
                binary="pdftoppm",
            )
            del output  # pdftoppm writes the image to disk; stdout is empty on success
            produced = sorted(Path(tmp).glob("page-*.png"))
            if not produced:
                raise OcrFailed(f"pdftoppm produced no image for page {page}")
            return produced[0].read_bytes()


class TesseractCliOcrEngine:
    """Recognize one rendered page image with the tesseract CLI in TSV mode (ADR 0025 D3)."""

    def __init__(self, language: str = "eng") -> None:
        self._language = language

    def recognize_page(self, page_image: bytes, language: str) -> OcrPageResult:
        """Recognize one PNG page image; text plus mean word confidence, typed failures only."""
        selected = language if language else self._language
        with tempfile.TemporaryDirectory(prefix="rsvp-ocr-") as tmp:
            image_path = Path(tmp) / "page.png"
            image_path.write_bytes(page_image)
            tsv = _run(
                ["tesseract", str(image_path), "stdout", "-l", selected, "tsv"],
                binary="tesseract",
            )
        text_lines: list[str] = []
        confidences: list[float] = []
        current_key: tuple[int, int, int] | None = None
        line_words: list[str] = []
        for row in tsv.splitlines()[1:]:  # the first TSV row is the column header
            columns = row.split("\t")
            if len(columns) != 12:
                continue
            level, block, par, line, _left, _top, _width, _height, conf, word = (
                columns[0],
                columns[2],
                columns[3],
                columns[4],
                columns[5],
                columns[6],
                columns[7],
                columns[8],
                columns[10],
                columns[11],
            )
            if level != "5":
                continue
            try:
                confidence = float(conf)
            except ValueError:
                continue
            if confidence < 0.0:
                confidence = 0.0
            # Finding 9 (round 3): every non-empty emitted word is content, so its confidence
            # belongs in the page mean — a zero-confidence word excluded from the mean skews the
            # reported confidence upward while its text is still used.
            if word.strip():
                confidences.append(confidence / 100.0)
            key = (int(block), int(par), int(line))
            if key != current_key:
                if line_words:
                    text_lines.append(" ".join(line_words))
                line_words = []
                current_key = key
            if word.strip():
                line_words.append(word.strip())
        if line_words:
            text_lines.append(" ".join(line_words))
        text = "\n".join(text_lines).strip()
        mean_confidence = statistics.mean(confidences) if confidences else 0.0
        return OcrPageResult(text=text, confidence=round(mean_confidence, 4))


__all__ = ["OcrUnavailable", "PdfRasterizer", "TesseractCliOcrEngine"]
