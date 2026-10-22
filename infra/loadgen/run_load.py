"""Load generator runner (F9-05 S1/S2, ADR 0051 D1-D3).

Runs against the LIVE stack through the real proxy — the target environment itself. Zero new
dependencies: httpx comes from the API's dev requirements. This is a host-side dev tool, not part
of the application.

Scenarios (ADR 0051 D2 — exactly the pilot feature set, MODEL_MODE disabled):
- `e2e`    create → start upload → relay one part → complete → request ingestion → poll to ready
           → fetch content → delete. Ingestion wait (request→ready) is reported separately: that
           wait IS the queue latency a real reader experiences.
- `reader` hot-path reads of an existing document: list, content range, reading position, summary.
- `large`  one large-document E2E pass (default 2 MB): ingestion timing at size.

Usage:
    .venv/bin/python infra/loadgen/run_load.py --scenario e2e --users 3 --duration 30

Credentials default to the seeded synthetic pilot user; override with --email/--password or
RSVP_LOAD_EMAIL / RSVP_LOAD_PASSWORD. Logins are rate-limited (F9-01): one login per worker per
run, so keep --users well under the login window limit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx

from infra.loadgen.report import summarize

DEFAULT_EMAIL = "lector8@example.invalid"
DEFAULT_PASSWORD = "Capitulo8-2026!"
SMALL_DOC_KB = 24
LARGE_DOC_MB = 2.0
POLL_INTERVAL_S = 0.2
POLL_DEADLINE_S = 60.0


class LoadRun:
    """One worker's HTTP session with per-request latency and error accounting."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.latencies: list[float] = []
        self.errors = 0
        self.error_details: list[str] = []
        self.ingest_waits: list[float] = []

    async def request(
        self, method: str, url: str, *, expected_statuses: frozenset[int] = frozenset(), **kwargs: object
    ) -> httpx.Response:
        started = time.perf_counter()
        try:
            response = await self.client.request(method, url, **kwargs)  # type: ignore[arg-type]
            latency = (time.perf_counter() - started) * 1000
            self.latencies.append(latency)
            if response.status_code >= 400 and response.status_code not in expected_statuses:
                self.errors += 1
                self.error_details.append(f"{method} {url} -> {response.status_code}")
            return response
        except httpx.HTTPError as exc:
            self.errors += 1
            self.error_details.append(f"{method} {url} -> {type(exc).__name__}")
            raise

    async def login(self, email: str, password: str) -> None:
        response = await self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        if response.status_code >= 400:
            raise SystemExit(f"login failed with {response.status_code}: {response.text[:200]}")
        # The production overlay marks both cookies Secure, so httpx refuses to send them over the
        # plain-http loopback this tool targets. Attach them explicitly; the CSRF contract still
        # holds (security.py): unsafe methods carry X-CSRF-Token alongside the session cookie.
        session = response.cookies.get("rsvp_session")
        csrf = response.cookies.get("rsvp_csrf")
        if not session or not csrf:
            raise SystemExit("login response did not carry the expected session/CSRF cookies")
        self.client.headers["Cookie"] = f"rsvp_session={session}; rsvp_csrf={csrf}"
        self.client.headers["X-CSRF-Token"] = csrf


async def _create_and_ingest(run: LoadRun, *, title: str, text: str) -> tuple[str | None, float | None]:
    """One full E2E pass; returns (document_id, ingest_wait_seconds) — (None, None) on failure."""
    created = await run.request(
        "POST",
        "/api/v1/documents",
        json={"title": title},
    )
    if created.status_code != 201:
        return None, None
    document_id = created.json()["document_id"]

    payload = text.encode("utf-8")
    started = await run.request(
        "POST",
        f"/api/v1/documents/{document_id}/uploads",
        json={"content_type": "text/markdown", "expected_size_bytes": len(payload)},
    )
    if started.status_code != 201:
        await run.request("DELETE", f"/api/v1/documents/{document_id}")
        return None, None
    upload_id = started.json()["upload_id"]

    part = await run.request(
        "PUT",
        f"/api/v1/documents/{document_id}/uploads/{upload_id}/parts/1",
        content=payload,
        headers={"Content-Type": "application/octet-stream"},
    )
    if part.status_code >= 400:
        await run.request("DELETE", f"/api/v1/documents/{document_id}")
        return None, None
    etag = part.json()["etag"]

    completed = await run.request(
        "POST",
        f"/api/v1/uploads/{upload_id}/complete",
        json={"parts": [{"part_number": 1, "etag": etag}]},
    )
    if completed.status_code >= 400:
        await run.request("DELETE", f"/api/v1/documents/{document_id}")
        return None, None

    ingestion = await run.request("POST", f"/api/v1/documents/{document_id}/ingestion")
    if ingestion.status_code != 202:
        await run.request("DELETE", f"/api/v1/documents/{document_id}")
        return None, None
    ingest_started = time.perf_counter()

    status_value = ""
    while status_value not in ("ready", "failed") and (time.perf_counter() - ingest_started) < POLL_DEADLINE_S:
        await asyncio.sleep(POLL_INTERVAL_S)
        processing = await run.request("GET", f"/api/v1/documents/{document_id}/processing")
        if processing.status_code == 200:
            status_value = processing.json().get("status", "")
    ingest_wait = time.perf_counter() - ingest_started

    await run.request(
        "GET",
        f"/api/v1/documents/{document_id}/content",
        headers={"Range": "bytes=0-4095"},
    )
    await run.request("DELETE", f"/api/v1/documents/{document_id}")
    return document_id, (None if status_value != "ready" else ingest_wait)


def _sample_markdown(size_bytes: int, salt: str) -> str:
    """Synthetic markdown of ~size_bytes with a unique header.

    The salt makes each document's bytes unique on purpose: identical bytes would collapse onto an
    existing job through the content-addressed dedup (ADR on idempotent ingestion) and the new
    document would never reach `ready`, skewing the E2E report with spurious 422s.
    """

    paragraph = (
        "La lectura rápida requiere fijaciones cortas y un pivote estable. "
        "El motor calcula el ORP de cada token y temporiza el plan.\n\n"
    )
    repeats = max(1, (size_bytes - len(salt)) // len(paragraph.encode("utf-8")))
    return f"# {salt}\n\n" + paragraph * repeats


async def _e2e_worker(run: LoadRun, deadline: float, size_bytes: int, interval: float) -> None:
    while time.monotonic() < deadline:
        text = _sample_markdown(size_bytes, uuid.uuid4().hex)
        _, wait = await _create_and_ingest(run, title=f"load-{uuid.uuid4().hex[:8]}", text=text)
        if wait is not None:
            run.ingest_waits.append(wait)
        if interval:
            await asyncio.sleep(interval)


async def _reader_worker(run: LoadRun, deadline: float, document_id: str, interval: float) -> None:
    while time.monotonic() < deadline:
        offset = int(time.monotonic() * 100) % 4096
        await run.request("GET", "/api/v1/documents?page=1")
        await run.request(
            "GET",
            f"/api/v1/documents/{document_id}/content",
            headers={"Range": f"bytes={offset}-{offset + 8191}"},
        )
        await run.request(
            "GET",
            f"/api/v1/documents/{document_id}/reading/position",
            params={"device_id": "loadgen"},
            expected_statuses=frozenset({404}),  # honest empty before any position was saved
        )
        await run.request("GET", f"/api/v1/documents/{document_id}/reading/summary")
        if interval:
            await asyncio.sleep(interval)


async def _pick_reader_document(run: LoadRun) -> str | None:
    listing = await run.request("GET", "/api/v1/documents?page=1")
    if listing.status_code != 200:
        return None
    documents = listing.json().get("documents", [])
    if not documents:
        document_id, _ = await _create_and_ingest(
            run, title="load-reader-seed", text=_sample_markdown(SMALL_DOC_KB * 1024, uuid.uuid4().hex)
        )
        return document_id
    return documents[0]["document_id"]


def _wait_summary(run: LoadRun) -> dict[str, float | int]:
    waits_ms = [w * 1000 for w in run.ingest_waits]
    summary = summarize(waits_ms, errors=0, duration_seconds=1.0)
    return {
        "count": summary.requests,
        "p50_ms": round(summary.p50_ms, 1),
        "p95_ms": round(summary.p95_ms, 1),
        "max_ms": round(summary.max_ms, 1),
    }


async def _run(args: argparse.Namespace) -> dict[str, object]:
    deadline = time.monotonic() + args.duration
    runs = [LoadRun(httpx.AsyncClient(base_url=args.base_url, timeout=30.0)) for _ in range(args.users)]
    try:
        for run in runs:
            await run.login(args.email, args.password)

        reader_document: str | None = None
        if args.scenario == "reader":
            reader_document = await _pick_reader_document(runs[0])
            if reader_document is None:
                raise SystemExit("reader scenario needs at least one ingested document")
        elif args.scenario == "large":
            _, wait = await _create_and_ingest(
                runs[0],
                title=f"load-large-{uuid.uuid4().hex[:8]}",
                text=_sample_markdown(int(LARGE_DOC_MB * 1024 * 1024), uuid.uuid4().hex),
            )
            if wait is not None:
                runs[0].ingest_waits.append(wait)

        if args.scenario == "reader":
            await asyncio.gather(*[_reader_worker(run, deadline, reader_document or "", args.interval) for run in runs])
        else:
            size = LARGE_DOC_MB * 1024 * 1024 if args.scenario == "large" else SMALL_DOC_KB * 1024
            await asyncio.gather(*[_e2e_worker(run, deadline, int(size), args.interval) for run in runs])
    finally:
        for run in runs:
            await run.client.aclose()

    all_latencies = [lat for run in runs for lat in run.latencies]
    all_errors = sum(run.errors for run in runs)
    all_waits = [w for run in runs for w in run.ingest_waits]
    summary = summarize(all_latencies, errors=all_errors, duration_seconds=args.duration)
    report: dict[str, object] = {
        "scenario": args.scenario,
        "base_url": args.base_url,
        "users": args.users,
        "duration_seconds": args.duration,
        "requests": summary.requests,
        "errors": summary.errors,
        "error_rate": round(summary.error_rate, 4),
        "p50_ms": round(summary.p50_ms, 1),
        "p95_ms": round(summary.p95_ms, 1),
        "max_ms": round(summary.max_ms, 1),
        "rps": round(summary.rps, 2),
    }
    if args.scenario in ("e2e", "large") and all_waits:
        run_all = LoadRun(httpx.AsyncClient())  # shell only to reuse _wait_summary
        run_all.ingest_waits = all_waits
        report["ingest_wait"] = _wait_summary(run_all)
    error_lines = [line for run in runs for line in run.error_details]
    if error_lines:
        report["errors_detail"] = error_lines[:10]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="RSVP load generator (F9-05)")
    parser.add_argument("--scenario", choices=["e2e", "reader", "large"], required=True)
    parser.add_argument("--users", type=int, default=3)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument(
        "--interval",
        type=float,
        default=0.0,
        help="sleep between scenario iterations per worker (soak pacing)",
    )
    parser.add_argument("--base-url", default=os.environ.get("RSVP_LOAD_BASE_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--email", default=os.environ.get("RSVP_LOAD_EMAIL", DEFAULT_EMAIL))
    parser.add_argument("--password", default=os.environ.get("RSVP_LOAD_PASSWORD", DEFAULT_PASSWORD))
    args = parser.parse_args()

    report = asyncio.run(_run(args))
    print(json.dumps(report, indent=2))
    return 0 if report.get("error_rate", 1.0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
