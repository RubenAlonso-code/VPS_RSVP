"""Policy-matrix decision tests (F7-01, ADR 0038 D3/D4, S1/S2).

One pure function decides allow/deny from (mode, consent, document policy, budget state) and
returns a reason. Denial short-circuits: denied content never reaches an adapter. Disabled mode
is fully supported — a typed honest denial, not an error path.
"""

from __future__ import annotations

import pytest
from app.domain.ai import (
    DocumentAiPolicy,
    GatewayMode,
    PolicyDenied,
    evaluate_generation_policy,
)


def test_the_policy_is_pure_and_returns_a_structured_decision() -> None:
    decision = evaluate_generation_policy(
        mode=GatewayMode.DISABLED,
        consent=True,
        document_policy=DocumentAiPolicy.ALLOWED,
    )
    assert decision.allowed is False
    assert decision.reason == "mode-disabled"


def test_disabled_mode_denies_everything_with_a_typed_honest_reason() -> None:
    """The product's default posture: disabled is a normal outcome, not a crash (D4)."""
    for consent, policy in ((True, DocumentAiPolicy.ALLOWED), (False, DocumentAiPolicy.BLOCKED)):
        decision = evaluate_generation_policy(
            mode=GatewayMode.DISABLED, consent=consent, document_policy=policy
        )
        assert decision.allowed is False
        assert decision.reason == "mode-disabled"


def test_consent_is_required_before_any_provider_dispatch() -> None:
    for mode in (GatewayMode.LOCAL, GatewayMode.CLOUD, GatewayMode.HYBRID):
        decision = evaluate_generation_policy(
            mode=mode, consent=False, document_policy=DocumentAiPolicy.ALLOWED
        )
        assert decision.allowed is False
        assert decision.reason == "consent-missing"


def test_document_policy_gates_dispatch_even_with_consent() -> None:
    for mode in (GatewayMode.LOCAL, GatewayMode.CLOUD, GatewayMode.HYBRID):
        for policy in (DocumentAiPolicy.BLOCKED, DocumentAiPolicy.UNSET):
            decision = evaluate_generation_policy(
                mode=mode, consent=True, document_policy=policy
            )
            assert decision.allowed is False
            assert decision.reason == "document-policy"


def test_allowed_path_requires_mode_consent_and_document_policy_together() -> None:
    for mode in (GatewayMode.LOCAL, GatewayMode.CLOUD, GatewayMode.HYBRID):
        decision = evaluate_generation_policy(
            mode=mode, consent=True, document_policy=DocumentAiPolicy.ALLOWED
        )
        assert decision.allowed is True
        assert decision.reason is None


def test_denial_is_a_typed_error_that_adapters_raise_without_touching_providers() -> None:
    decision = evaluate_generation_policy(
        mode=GatewayMode.DISABLED, consent=True, document_policy=DocumentAiPolicy.ALLOWED
    )
    error = PolicyDenied.from_decision(decision)
    assert error.reason == "mode-disabled"
    assert "disabled" in str(error)


def test_unknown_modes_are_refused_at_the_type_level() -> None:
    with pytest.raises(ValueError):
        GatewayMode("enterprise")
