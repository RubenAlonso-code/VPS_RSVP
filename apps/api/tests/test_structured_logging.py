"""The structured event log's allowlist and redaction contracts (F9-02, ADR 0048 D1/D2).

Pinned here: the fixed field allowlist (unknown fields are refused loudly, never silently
dropped), one redaction path shared with the audit trail, and the F9-02 acceptance criterion at
its enforceable boundary: content (documents, prompts, answers) cannot enter as log fields, and
free-text `detail` is redacted (signed URLs, credentials, tokens) and bounded. Prose in `detail`
stays the caller's documented responsibility — no redactor can classify arbitrary text.
"""

from __future__ import annotations

import logging

import pytest
from app.adapters.observability.structured import LOG_FIELDS, StructuredLogger


class Capture(logging.Handler):
    """A log sink that keeps records for assertions."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture()
def captured() -> tuple[StructuredLogger, Capture]:
    sink = Capture()
    logger = logging.getLogger("test.structured")
    logger.handlers = [sink]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    return StructuredLogger(logger), sink


def fields_of(record: logging.LogRecord) -> dict[str, object]:
    return {name: value for name, value in vars(record).items() if name in LOG_FIELDS}


class TestAllowlist:
    def test_known_fields_reach_the_sink(self, captured) -> None:
        logger, sink = captured
        logger.event("job_claimed", job_id="job-1", job_type="ingest_document", attempt=2, status="claimed")
        fields = fields_of(sink.records[0])
        assert fields["event"] == "job_claimed"
        assert fields["job_id"] == "job-1"
        assert fields["attempt"] == 2

    def test_unknown_fields_are_refused_not_dropped(self, captured) -> None:
        logger, _ = captured
        with pytest.raises(ValueError, match="payload"):
            logger.event("upload_accepted", payload=b"secret document bytes")

    def test_content_cannot_enter_as_fields(self, captured) -> None:
        """Document text, prompts, and answers have no allowlisted field (F9-02 acceptance)."""
        logger, _ = captured
        with pytest.raises(ValueError):
            logger.event("job_claimed", document_text="The Aztec codex describes the ritual calendar.")
        with pytest.raises(ValueError):
            logger.event("enrichment_dispatched", prompt="summarize chapter 8")
        with pytest.raises(ValueError):
            logger.event("enrichment_completed", answer="the calendar has 18 months")

    def test_free_text_only_travels_through_detail_and_is_redacted(self, captured) -> None:
        logger, sink = captured
        logger.event(
            "job_failed",
            job_id="job-2",
            detail="parser refused https://signed.example.invalid/objects/abc?sig=deadbeef",
        )
        fields = fields_of(sink.records[0])
        assert fields["event"] == "job_failed"
        assert fields["detail"] == "parser refused https://signed.example.invalid/objects/abc?<redacted>"


class TestDetailRedaction:
    """`detail` is the only free-text field; the shared redactor neutralizes bearer material."""

    @pytest.mark.parametrize(
        ("leak", "marker"),
        [
            ("https://storage.example.invalid/objects/doc?X-Amz-Signature=deadbeef", "X-Amz-Signature"),
            ("password=hunter2", "hunter2"),
            ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.e30.signature", "eyJhbGciOiJIUzI1NiJ9"),
            ("api_key=sk-live-abcdefgh", "sk-live-abcdefgh"),
        ],
    )
    def test_bearer_material_never_reaches_the_sink(self, captured, leak: str, marker: str) -> None:
        logger, sink = captured
        logger.event("job_failed", job_id="job-3", detail=leak)
        rendered = sink.records[0].getMessage()
        assert marker not in rendered
        assert marker not in str(fields_of(sink.records[0]))

    def test_detail_is_bounded(self, captured) -> None:
        logger, sink = captured
        logger.event("job_failed", job_id="job-4", detail="x" * 10_000)
        assert len(str(fields_of(sink.records[0]).get("detail", ""))) < 10_000
