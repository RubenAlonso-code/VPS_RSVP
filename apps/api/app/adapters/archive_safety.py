"""Archive container safety (package F4-02, ADR 0022, SG-2).

The one module every container format (DOCX now, EPUB next) shares. It answers a single question:
*may this ZIP be opened at all, and what may be read out of it?* Everything else — format semantics —
belongs to the format adapter.

The threat model is the untrusted container: zip bombs (compression ratio, expanded totals),
path traversal in entry names, symlink entries that would materialize outside the workspace,
duplicate names that make "the entry" ambiguous, encrypted entries whose cost cannot be bounded,
and CPU/time exhaustion through many or adversarial members. Each rule raises a typed
`ArchiveRejected` naming the offending entry when there is one, so the processing row's bounded
error is actionable without the operator opening the archive themselves.

Deliberately stdlib-only (`zipfile`): every limit here is ours, and no third-party parser gets to
decide safety on our behalf (ADR 0022 D3). XML hardening — no DOCTYPE, no external entities, depth
caps — lives with the format adapter's reader, which knows which parts it reads; the container
level bounds what any reader can spend.
"""

from __future__ import annotations

import io
import time
import zipfile
from dataclasses import dataclass

from app.domain.errors import InvalidValue

# Mode bits for a symlink entry, shifted into the high half zipfile uses for Unix permissions.
_SYMLINK_MODE = 0o120000
_MODE_MASK = 0o170000
_ENCRYPTED_FLAG = 0x1


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    """The resource envelope one container may consume (ADR 0022 D3 defaults, pinned by tests).

    Every bound is generous for legitimate documents and hostile to adversarial ones; changing a
    default is a deliberate contract change, not a tuning knob.
    """

    max_entries: int = 512
    max_total_expanded_bytes: int = 64 * 1024 * 1024
    max_entry_expanded_bytes: int = 32 * 1024 * 1024
    max_compression_ratio: int = 200
    deadline_seconds: float = 10.0


class ArchiveRejected(InvalidValue):
    """One container violated the archive envelope; `entry` names the offender when there is one."""

    def __init__(self, reason: str, *, entry: str | None = None) -> None:
        self.entry = entry
        suffix = f" (entry {entry!r})" if entry is not None else ""
        super().__init__(f"archive rejected: {reason}{suffix}")


class SafeZipArchive:
    """A verified handle over one container: named reads only, per-entry bounded, deadline-checked."""

    def __init__(self, archive: zipfile.ZipFile, limits: ArchiveLimits, deadline: float) -> None:
        self._archive = archive
        self._limits = limits
        self._deadline = deadline

    def names(self) -> tuple[str, ...]:
        """The verified entry names, in container order."""
        return tuple(self._archive.namelist())

    def read(self, name: str) -> bytes:
        """Read one named member under the per-entry expanded cap and the wall-clock deadline.

        The open-time checks run against declared metadata; this loop re-enforces the expanded
        cap against the actual bytes, so a container that lies about its sizes still cannot
        over-expand memory (defense in depth, ADR 0022 D3).
        """
        self._check_deadline()
        try:
            member = self._archive.open(name)
        except KeyError as error:
            raise InvalidValue(f"archive rejected: no entry {name!r} in the container") from error
        except RuntimeError as error:
            # zipfile raises a bare RuntimeError for encrypted entries; it must land in the
            # typed rejection, not escape as an unhandled 500 (cleanup P1 item 7).
            raise ArchiveRejected(f"archive rejected: entry {name!r} cannot be opened: {error}", entry=name) from error
        with member:
            chunks: list[bytes] = []
            total = 0
            while chunk := member.read(65536):
                # The deadline is re-enforced per chunk: a slowly expanding entry cannot read
                # on past the wall clock (cleanup P1 item 6).
                self._check_deadline()
                total += len(chunk)
                if total > self._limits.max_entry_expanded_bytes:
                    raise ArchiveRejected(
                        f"entry expands beyond the per-entry cap of {self._limits.max_entry_expanded_bytes} bytes",
                        entry=name,
                    )
                chunks.append(chunk)
        return b"".join(chunks)

    def _check_deadline(self) -> None:
        if time.monotonic() >= self._deadline:
            raise ArchiveRejected(f"extraction exceeded the {self._limits.deadline_seconds}s deadline")


def safe_zip(data: bytes, limits: ArchiveLimits | None = None) -> SafeZipArchive:
    """Open and verify one container against the envelope; the handle allows bounded named reads.

    Verification happens up front, against declared metadata, before any member is decompressed:
    entry count, traversal-shaped names, symlinks, encryption, duplicates, per-entry and total
    expanded bytes, and compression ratio. Not a ZIP at all is an `InvalidValue`, not a crash.
    """
    active = limits if limits is not None else ArchiveLimits()
    deadline = time.monotonic() + active.deadline_seconds
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception as error:  # zipfile.BadZipFile and anything else the container provokes
        raise InvalidValue(f"archive rejected: not a readable zip container ({error})") from error

    infos = archive.infolist()
    if len(infos) > active.max_entries:
        raise ArchiveRejected(f"{len(infos)} entries exceed the cap of {active.max_entries}")

    seen: set[str] = set()
    total_declared = 0
    for info in infos:
        _check_entry_name(info.filename)
        mode = (info.external_attr >> 16) & _MODE_MASK
        if mode == _SYMLINK_MODE:
            raise ArchiveRejected("symlink entries are never materialized", entry=info.filename)
        if info.flag_bits & _ENCRYPTED_FLAG:
            raise ArchiveRejected("encrypted entries cannot be bounded and are refused", entry=info.filename)
        if info.filename in seen:
            raise ArchiveRejected("duplicate entry name makes the container ambiguous", entry=info.filename)
        seen.add(info.filename)
        if info.file_size > active.max_entry_expanded_bytes:
            raise ArchiveRejected(
                f"entry declares {info.file_size} expanded bytes beyond the per-entry cap "
                f"of {active.max_entry_expanded_bytes}",
                entry=info.filename,
            )
        if info.compress_size > 0 and info.file_size // info.compress_size > active.max_compression_ratio:
            raise ArchiveRejected(
                f"entry declares a compression ratio above the cap of {active.max_compression_ratio}:1",
                entry=info.filename,
            )
        total_declared += info.file_size
        if total_declared > active.max_total_expanded_bytes:
            raise ArchiveRejected(
                f"entries declare {total_declared} expanded bytes beyond the total cap "
                f"of {active.max_total_expanded_bytes}",
                entry=info.filename,
            )
        if time.monotonic() >= deadline:
            raise ArchiveRejected(f"extraction exceeded the {active.deadline_seconds}s deadline")

    return SafeZipArchive(archive, active, deadline)


def _check_entry_name(name: str) -> None:
    """Refuse every name that would escape the container if materialized (ADR 0022 D3)."""
    if "\\" in name:
        raise ArchiveRejected("entry name uses backslash path separators", entry=name)
    if name.startswith("/"):
        raise ArchiveRejected("entry name is an absolute path", entry=name)
    if any(part == ".." for part in name.split("/")):
        raise ArchiveRejected("entry name contains a '..' traversal segment", entry=name)


__all__ = ["ArchiveLimits", "ArchiveRejected", "SafeZipArchive", "safe_zip"]
