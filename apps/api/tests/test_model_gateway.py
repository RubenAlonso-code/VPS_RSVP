"""Gateway adapter decision tests (F7-01, ADR 0038 D3-D5, S1/S5).

Disabled mode is fully supported: a typed honest denial, and the fake adapter never sees the
request. Cloud/local answer honestly that no adapter is configured. The daily budget ledger
denies a request that would push the UTC day past the ceiling, and denied requests never record
spend.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.model_gateway import (
    BudgetLedger,
    DisabledModelAdapter,
    FakeModelAdapter,
    ModelGatewayService,
    NoAdapterConfigured,
)
from app.domain.ai import (
    DocumentAiPolicy,
    GatewayMode,
    GenerationRequest,
    PolicyDenied,
)

NOW = datetime(2026, 10, 19, tzinfo=UTC)


def _request(**overrides: object) -> GenerationRequest:
    values: dict[str, object] = {
        "purpose": "enrichment",
        "prompt": "hola",
        "consent": True,
        "document_policy": DocumentAiPolicy.ALLOWED,
    }
    values.update(overrides)
    return GenerationRequest(**values)  # type: ignore[arg-type]


def test_disabled_mode_returns_a_typed_denial_and_the_fake_adapter_never_sees_it() -> None:
    """Denial short-circuits: the adapter is not consulted at all (D3)."""
    fake = FakeModelAdapter()
    gateway = ModelGatewayService(mode=GatewayMode.DISABLED, adapter=DisabledModelAdapter(), budget=None)
    with pytest.raises(PolicyDenied) as denied:
        gateway.generate(_request())
    assert denied.value.reason == "mode-disabled"
    assert fake.calls == []


def test_cloud_and_local_modes_answer_honestly_without_a_configured_adapter() -> None:
    """D1: no provider ships in this package — the modes are wired but refuse honestly."""
    for mode in (GatewayMode.CLOUD, GatewayMode.LOCAL):
        gateway = ModelGatewayService(mode=mode, adapter=None, budget=None)
        with pytest.raises(NoAdapterConfigured) as missing:
            gateway.generate(_request())
        assert mode.value in str(missing.value)


def test_hybrid_mode_requires_an_adapter_too() -> None:
    gateway = ModelGatewayService(mode=GatewayMode.HYBRID, adapter=None, budget=None)
    with pytest.raises(NoAdapterConfigured):
        gateway.generate(_request())


def test_allowed_request_reaches_the_adapter_and_returns_metadata() -> None:
    fake = FakeModelAdapter(text="respuesta", model_version="fake-1")
    gateway = ModelGatewayService(mode=GatewayMode.CLOUD, adapter=fake, budget=None)
    response = gateway.generate(_request(prompt_version="v2", schema_version="v3"))
    assert response.text == "respuesta"
    assert response.metadata.purpose == "enrichment"
    assert response.metadata.adapter == "fake"
    assert response.metadata.model_version == "fake-1"
    assert response.metadata.prompt_version == "v2"
    assert response.metadata.schema_version == "v3"
    assert response.metadata.latency_ms >= 0
    assert fake.calls == ["enrichment"]


def test_denials_from_consent_and_document_policy_never_reach_the_adapter() -> None:
    fake = FakeModelAdapter()
    gateway = ModelGatewayService(mode=GatewayMode.CLOUD, adapter=fake, budget=None)
    with pytest.raises(PolicyDenied) as denied:
        gateway.generate(_request(consent=False))
    assert denied.value.reason == "consent-missing"
    with pytest.raises(PolicyDenied) as blocked:
        gateway.generate(_request(document_policy=DocumentAiPolicy.BLOCKED))
    assert blocked.value.reason == "document-policy"
    assert fake.calls == []


def test_zero_budget_denies_every_chargeable_request() -> None:
    ledger = BudgetLedger(daily_budget_usd=0.0)
    fake = FakeModelAdapter()
    gateway = ModelGatewayService(mode=GatewayMode.CLOUD, adapter=fake, budget=ledger, clock=lambda: NOW)
    with pytest.raises(PolicyDenied) as denied:
        gateway.generate(_request())
    assert denied.value.reason == "budget-exhausted"
    assert fake.calls == []


def test_recorded_spend_counts_toward_the_ceiling_and_resets_across_days() -> None:
    ledger = BudgetLedger(daily_budget_usd=1.0)
    ledger.record(NOW, 0.4)
    assert ledger.allows(NOW, 0.5) is True
    ledger.record(NOW, 0.5)
    # 0.9 recorded: another 0.2 would cross the 1.0 ceiling.
    assert ledger.allows(NOW, 0.2) is False
    assert ledger.allows(NOW, 0.1) is True
    tomorrow = NOW + timedelta(days=1)
    assert ledger.allows(tomorrow, 0.9) is True


def test_denied_requests_do_not_record_spend() -> None:
    ledger = BudgetLedger(daily_budget_usd=1.0)
    gateway = ModelGatewayService(
        mode=GatewayMode.DISABLED, adapter=DisabledModelAdapter(), budget=ledger, clock=lambda: NOW
    )
    with pytest.raises(PolicyDenied):
        gateway.generate(_request())
    assert ledger.total_spend(NOW) == 0.0


def test_the_disabled_adapter_honors_the_contract_standalone() -> None:
    """The disabled adapter is a deliverable: it implements the contract honestly by itself."""
    with pytest.raises(PolicyDenied) as denied:
        DisabledModelAdapter().generate(_request())
    assert denied.value.reason == "mode-disabled"
