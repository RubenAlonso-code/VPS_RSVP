"""The local ClamAV scanner adapter (ADR 0027 D2).

One ephemeral temp file per scan — the same "stored privately = not stored" posture as the OCR
page images — one subprocess call under a wall-clock budget, and clamscan's documented exit-code
contract: 0 clean, 1 infected, 2 engine error. Every failure maps to the typed family; nothing is
silently ignored.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app.adapters.malware_scanner import MalwareFound, MalwareScanUnavailable, MalwareScanVerdict


def _signature_of(stdout: str) -> str:
    """Extract the bounded signature name from clamscan's `path: SIGNATURE FOUND` output."""
    for line in stdout.splitlines():
        if line.endswith("FOUND"):
            return line.split("FOUND", 1)[0].rsplit(":", 1)[-1].strip()
    return ""


class ClamavScanner:
    """Scan bytes with the local `clamscan` binary under a strict wall-clock budget."""

    def __init__(self, *, binary: str = "clamscan", timeout_seconds: float = 60.0) -> None:
        self._binary = binary
        self._timeout = timeout_seconds

    def scan(self, data: bytes) -> MalwareScanVerdict:
        """Return an explicit clean verdict, or refuse with the typed failure family."""
        with tempfile.TemporaryDirectory(prefix="rsvp-scan-") as tmp:
            sample = Path(tmp) / "sample.bin"
            sample.write_bytes(data)
            try:
                completed = subprocess.run(
                    [self._binary, "--no-summary", str(sample)],
                    capture_output=True,
                    timeout=self._timeout,
                    check=False,
                )
            except FileNotFoundError as error:
                raise MalwareScanUnavailable(f"scan engine {self._binary} is not installed") from error
            except subprocess.TimeoutExpired as error:
                raise MalwareScanUnavailable(f"scan exceeded the {self._timeout}s budget") from error
        if completed.returncode == 0:
            return MalwareScanVerdict(clean=True, engine=Path(self._binary).name)
        if completed.returncode == 1:
            signature = _signature_of(completed.stdout.decode("utf-8", errors="replace"))
            raise MalwareFound(signature or "unknown signature")
        raise MalwareScanUnavailable("scan engine reported an internal error")


__all__ = ["ClamavScanner"]
