"""Consistency checker domain (F9-04 S4, ADR 0050 D5).

Pure classification of database-vs-storage drift. The checker's adapter streams storage to compute
actual digests and queries the database for recorded ones; this module only decides what the two
mappings mean:

- **missing** — the database references a storage key that storage does not serve (data loss or a
  broken delete path);
- **orphan** — storage serves a key nothing references (leaked bytes, usually a half-deleted flow);
- **mismatch** — both sides have the key but the served bytes do not match the recorded digest.

Some references carry no recorded digest (`None`): presence-only. Every defect list is sorted, so
two runs of the same stack produce diffable reports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ConsistencyReport:
    """Sorted defect lists; empty everywhere means the stack is consistent."""

    missing: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)

    @property
    def defect_count(self) -> int:
        return len(self.missing) + len(self.orphans) + len(self.mismatches)


def classify_references(*, expected: Mapping[str, str | None], present: Mapping[str, str]) -> ConsistencyReport:
    """Compare recorded references (`expected`, digest may be None) against storage (`present`)."""
    missing = sorted(key for key in expected if key not in present)
    orphans = sorted(key for key in present if key not in expected)
    mismatches = sorted(
        key for key, digest in expected.items() if digest is not None and key in present and present[key] != digest
    )
    return ConsistencyReport(missing=missing, orphans=orphans, mismatches=mismatches)
