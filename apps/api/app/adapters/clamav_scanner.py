"""The local ClamAV scanner adapter (ADR 0027 D2).

One ephemeral temp file per scan — the same "stored privately = not stored" posture as the OCR
page images — one subprocess call under a wall-clock budget, and clamscan's documented exit-code
contract: 0 clean, 1 infected, 2 engine error. Every failure maps to the typed family; nothing is
silently ignored.
"""

from __future__ import annotations

import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.malware_scanner import MalwareFound, MalwareScanUnavailable, MalwareScanVerdict


def _signature_of(stdout: str) -> str:
    """Extract the bounded signature name from clamscan's `path: SIGNATURE FOUND` output."""
    for line in stdout.splitlines():
        if line.endswith("FOUND"):
            return line.split("FOUND", 1)[0].rsplit(":", 1)[-1].strip()
    return ""


def _signature_age_hours(version_stdout: str, *, now: datetime) -> float | None:
    """Parse the signature-database build date out of clamscan's `--version` output.

    Returns the database age in hours, or None when the output cannot prove a build date. The
    printed date carries no timezone; it is read as UTC for the delta, which a multi-hour bound
    absorbs (SG-2 R1-signature-freshness, cleanup round 3 P1 item 6).
    """
    for line in version_stdout.splitlines():
        parts = line.strip().split("/")
        if len(parts) < 3:
            continue
        try:
            built = datetime.strptime(parts[-1].strip(), "%a %b %d %H:%M:%S %Y")
        except ValueError:
            continue
        return max(0.0, (now - built.replace(tzinfo=UTC)).total_seconds() / 3600.0)
    return None


class ClamavScanner:
    """Scan bytes with the local `clamscan` binary under a strict wall-clock budget."""

    def __init__(
        self,
        *,
        binary: str = "clamscan",
        timeout_seconds: float = 60.0,
        max_signature_age_hours: float = 48.0,
    ) -> None:
        self._binary = binary
        self._timeout = timeout_seconds
        self._max_signature_age_hours = max_signature_age_hours

    def _ensure_signature_database_is_fresh(self) -> None:
        """Refuse the scan fail-closed unless the engine proves a fresh database (ADR 0027).

        A scan with outdated or unprovable signatures is an explicit refusal, never a silent
        pass-through with an old database (SG-2 R1-signature-freshness).
        """
        try:
            version = subprocess.run(
                [self._binary, "--version"],
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except FileNotFoundError as error:
            raise MalwareScanUnavailable(f"scan engine {self._binary} is not installed") from error
        except subprocess.TimeoutExpired as error:
            raise MalwareScanUnavailable(f"scan exceeded the {self._timeout}s budget") from error
        age = _signature_age_hours(version.stdout.decode("utf-8", errors="replace"), now=datetime.now(UTC))
        if age is None:
            raise MalwareScanUnavailable(
                f"scan engine {self._binary} did not report a parseable signature database version"
            )
        if age > self._max_signature_age_hours:
            raise MalwareScanUnavailable(
                f"virus signature database is {age:.1f} hours old "
                f"(limit {self._max_signature_age_hours:g}); refusing to scan stale signatures"
            )

    def scan(self, data: bytes) -> MalwareScanVerdict:
        """Return an explicit clean verdict, or refuse with the typed failure family."""
        self._ensure_signature_database_is_fresh()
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
