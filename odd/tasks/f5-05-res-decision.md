# F5-05 — Optional Reading Effectiveness Score (product decision gate)

The plan makes RES conditional on an explicit product decision. The gate was asked and answered;
the deliverable is the decision record (ADR 0032). No implementation exists or is planned.

## Specs

- **S1** — A decision record exists at `docs/decisions/0032-defer-reading-effectiveness-score.md`,
  documenting the deferral, its reasons, the re-evaluation conditions (D3), and the constraints
  any future RES must satisfy (D4).
- **S2** — No RES calculation, endpoint, or UI is added to the product; ADR 0031's raw measures
  remain the only reported outcomes.

## Tasks

- **T1** (S1, S2) — Ask the product gate; write ADR 0032 recording the decision. Commit: docs(res).
- **T2** (S1, S2) — Task doc closure and evidence for the VS3 gate.

## Log

- **L1** (2026-10-18) — "F5-05": user authorized the package. The product gate was asked with the
  plan's default (defer) and the alternative (implement RES v1); **the user chose to defer**.
- **L2** (2026-10-18) — ADR 0032 written (D1 defer, D2 raw measures only, D3 re-evaluation
  conditions, D4 future constraints). No code was touched; the package is documentation-only, so
  no native review applies (consistent with prior docs-only commits).
