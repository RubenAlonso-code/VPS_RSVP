"""Redaction and no-log decision tests (F7-01, ADR 0038 D6, S3/S6).

A redaction pass strips obvious personal identifiers from the prompt before any adapter call,
and the gateway never lets prompt or completion content reach a log — only metadata. The no-log
test guards the future: when logging appears, it must still never carry prompt bytes.
"""

from __future__ import annotations

import logging

import pytest
from app.adapters.model_gateway import (
    DisabledModelAdapter,
    FakeModelAdapter,
    ModelGatewayService,
)
from app.domain.ai import (
    DocumentAiPolicy,
    GatewayMode,
    GenerationRequest,
    PolicyDenied,
    redact_prompt,
)

PROMPT = "Contact juan.perez@example.invalid or call 4111111111111111 about documento 42."


def _request(prompt: str = PROMPT) -> GenerationRequest:
    return GenerationRequest(
        purpose="enrichment",
        prompt=prompt,
        consent=True,
        document_policy=DocumentAiPolicy.ALLOWED,
    )


def test_redaction_strips_emails_and_long_digit_runs() -> None:
    redacted = redact_prompt(PROMPT)
    assert "juan.perez@example.invalid" not in redacted
    assert "4111111111111111" not in redacted
    assert "[EMAIL]" in redacted
    assert "[NUM]" in redacted
    # Ordinary short numbers and words survive: redaction is conservative.
    assert "documento 42." in redacted


def test_redaction_leaves_clean_text_untouched() -> None:
    assert redact_prompt("Resumen del capítulo uno.") == "Resumen del capítulo uno."


def test_the_adapter_receives_the_redacted_prompt_never_the_raw_one() -> None:
    fake = FakeModelAdapter()
    gateway = ModelGatewayService(mode=GatewayMode.CLOUD, adapter=fake, budget=None)
    gateway.generate(_request())
    assert fake.prompts == [redact_prompt(PROMPT)]
    assert fake.prompts[0] != PROMPT


def test_the_gateway_never_logs_prompt_or_completion_content(caplog: pytest.LogCaptureFixture) -> None:
    """D6: when logging appears, it must still never carry prompt or completion bytes."""
    fake = FakeModelAdapter(text="respuesta secreta del modelo")
    gateway = ModelGatewayService(mode=GatewayMode.CLOUD, adapter=fake, budget=None)
    with caplog.at_level(logging.DEBUG):
        gateway.generate(_request())
    leaked = [
        record.getMessage()
        for record in caplog.records
        if PROMPT in record.getMessage() or "respuesta secreta" in record.getMessage()
    ]
    assert leaked == []


def test_the_disabled_path_never_logs_prompt_content(caplog: pytest.LogCaptureFixture) -> None:
    gateway = ModelGatewayService(mode=GatewayMode.DISABLED, adapter=DisabledModelAdapter(), budget=None)
    with caplog.at_level(logging.DEBUG), pytest.raises(PolicyDenied):
        gateway.generate(_request())
    leaked = [record.getMessage() for record in caplog.records if "juan.perez" in record.getMessage()]
    assert leaked == []
