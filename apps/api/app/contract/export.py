"""Write the canonical OpenAPI document to stdout.

Running inside the API container keeps one source of truth for the contract: the host needs no Python
dependencies and no second copy of the settings. The output is byte-stable, so the golden comparison
in `make contracts-check` is meaningful.

Usage, from the repository root:

    make contracts                      # rewrite packages/contracts/openapi.json
    make contracts-check                # regenerate and compare, then check compatibility
"""

from __future__ import annotations

import argparse
import json
import sys

from app.main import app


def canonical_json(document: dict) -> str:
    """Return the canonical serialisation of a specification document."""
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the canonical OpenAPI document to stdout.")
    parser.add_argument(
        "--output",
        default="-",
        help="Destination path, or '-' for stdout (the default).",
    )
    args = parser.parse_args(argv)

    text = canonical_json(app.openapi())

    if args.output == "-":
        sys.stdout.write(text)
        return 0

    with open(args.output, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(f"wrote {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
