"""Runtime factory decision tests for the model gateway (F7-01, ADR 0038 D1/D4, T5).

The factory turns the configured mode into the right gateway: disabled keeps the disabled
adapter (the product's default posture), active modes without a provider refuse honestly at
generation time, and an unknown mode string is a configuration error, not a silent fallback.
"""

from __future__ import annotations

import pytest
from app.adapters.model_gateway import (
    BudgetLedger,
    DisabledModelAdapter,
    NoAdapterConfigured,
)
from app.adapters.runtime import build_model_gateway
from app.domain.ai import DocumentAiPolicy, GatewayMode, GenerationRequest


def _request() -> GenerationRequest:
    return GenerationRequest(
        purpose="enrichment",
        prompt="hola",
        consent=True,
        document_policy=DocumentAiPolicy.ALLOWED,
    )


def test_disabled_mode_builds_the_disabled_adapter_and_the_budget_ledger() -> None:
    gateway = build_model_gateway(model_mode="disabled", daily_budget_usd=2.0)
    assert gateway._mode is GatewayMode.DISABLED
    assert isinstance(gateway._adapter, DisabledModelAdapter)
    assert isinstance(gateway._budget, BudgetLedger)
    assert gateway._budget.daily_budget_usd == 2.0


def test_active_modes_build_without_an_adapter_and_refuse_honestly_at_generation() -> None:
    for mode in ("cloud", "local", "hybrid"):
        gateway = build_model_gateway(model_mode=mode, daily_budget_usd=2.0)
        with pytest.raises(NoAdapterConfigured):
            gateway.generate(_request())


def test_an_unknown_mode_string_is_a_configuration_error_not_a_silent_fallback() -> None:
    with pytest.raises(ValueError):
        build_model_gateway(model_mode="enterprise", daily_budget_usd=0.0)
